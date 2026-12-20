# HTTP server of the framework (port 80): web interface + JSON API.
# Cooperative: tick() is called from the main loop, accepts and serves
# one request at a time (non-blocking for the loop).

import gc
import json
import socket

import store

MAX_HEADER = 2048
MAX_BODY = 2 * 1024 * 1024   # 2 MB: enough for BMP 480x800 upload (~1.15 MB)
INDEX = "www/index.html"


class Server:
    def __init__(self, app):
        self.app = app
        self.srv = None
        self.index = b""
        self.port = 80

    def start(self, port=80):
        self.port = port
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("0.0.0.0", port))
        self.srv.listen(5)
        self.reload_index()
        # server in its own thread: the main loop (display/sources/rotation)
        # never stays blocked by slow or idle connections
        import _thread
        _thread.stack_size(24576)
        _thread.start_new_thread(self._serve, ())
        print("server: listening on port", port)

    def _serve(self):
        while True:
            try:
                conn, addr = self.srv.accept()
            except Exception:
                continue
            try:
                self.handle(conn, addr)
            except Exception as e:
                print("server: conn error:", e)
            try:
                conn.close()
            except Exception:
                pass

    def reload_index(self):
        try:
            with open(INDEX) as f:
                self.index = f.read()
        except Exception as e:
            self.index = b"<html><body>UI not found: %s</body></html>" % str(e).encode()

    # ---------- cooperative loop ----------

    def tick(self, max_conns=6):
        for _ in range(max_conns):
            try:
                conn, addr = self.srv.accept()
            except OSError:
                return
            try:
                self.handle(conn, addr)
            except Exception as e:
                print("server: error", e)
            try:
                conn.close()
            except Exception:
                pass
            gc.collect()

    # ---------- protocol ----------

    def handle(self, conn, addr):
        """Keep-alive: each connection stays warm and serves multiple requests
        (browsers fire fetches in bursts on a single socket). Idle
        for ~1.2 s -> close: no more connections killed while the
        browser is about to reuse them (Gecko hang on /api/frame)."""
        for _ in range(12):
            conn.settimeout(1.2)
            buf = b""
            while b"\r\n\r\n" not in buf:
                if len(buf) > MAX_HEADER:
                    self._respond(conn, 431, b"text/plain", b"header too large")
                    return
                try:
                    chunk = conn.recv(512)
                except OSError:
                    return   # idle: close connection
                if not chunk:
                    return
                buf += chunk
            head, rest = buf.split(b"\r\n\r\n", 1)
            lines = head.split(b"\r\n")
            parts = lines[0].decode().split(" ")
            if len(parts) < 2:
                return
            method, path = parts[0].upper(), parts[1]
            if "?" in path:
                path, query = path.split("?", 1)
            else:
                query = ""
            clen = 0
            for ln in lines[1:]:
                if ln.lower().startswith(b"content-length:"):
                    try:
                        clen = int(ln.split(b":", 1)[1].strip())
                    except ValueError:
                        clen = 0
            if clen > MAX_BODY:
                self._respond(conn, 413, b"text/plain", b"body too large")
                return
            # Body reading with bytearray: amortized O(n) instead of O(n^2)
            # (with bytes += chunk a 1 MB BMP would do ~660 MB of memcpy)
            body = bytearray(rest)
            conn.settimeout(5)
            while len(body) < clen:
                try:
                    chunk = conn.recv(4096)
                except OSError:
                    break
                if not chunk:
                    break
                body.extend(chunk)
            body = bytes(body[:clen]) if clen else b""
            try:
                self.route(conn, method, path, query, body)
            except Exception as e:
                print("server: route error:", e)
                return

    def _send_all(self, conn, data):
        """Send everything: send() may accept fewer bytes (lwIP buffer full)
        or timeout if the client drains slowly -> retry with deadline.
        Fatal errors (connection closed by client) -> abandon immediately:
        retrying on a dead socket blocks the server for the whole deadline."""
        import time
        mv = memoryview(data)
        t0 = time.ticks_ms()
        conn.settimeout(2)
        while len(mv):
            try:
                n = conn.send(mv)
                if n:
                    mv = mv[n:]
                    t0 = time.ticks_ms()
            except OSError as e:
                # 104 ECONNRESET, 128 ENOTCONN, 32 EPIPE, 103 ECONNABORTED:
                # client is gone, no retry can save the send
                if e.args and isinstance(e.args[0], int) and e.args[0] in (32, 103, 104, 128):
                    raise OSError("client gone")
                time.sleep_ms(30)  # ETIMEDOUT/EAGAIN: buffer full, retry
            if time.ticks_ms() - t0 > 6000:
                raise OSError("send timeout")

    def _respond(self, conn, status, ctype, payload, extra_headers=None):
        if isinstance(payload, (dict, list)):
            payload = json.dumps(payload)
        if isinstance(payload, str):
            payload = payload.encode()
        head = "HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: no-store\r\nConnection: keep-alive\r\n" % (
            status, "OK" if status == 200 else "", ctype.decode() if isinstance(ctype, bytes) else ctype,
            len(payload))
        if extra_headers:
            for k, v in extra_headers.items():
                head += "%s: %s\r\n" % (k, v)
        try:
            self._send_all(conn, head.encode() + b"\r\n" + payload)
        except OSError as e:
            print("server: send failed:", e)

    def _json(self, conn, data, status=200):
        self._respond(conn, status, "application/json", json.dumps(data))

    def _err(self, conn, msg, status=400):
        self._json(conn, {"error": msg}, status)

    # ---------- routing ----------

    def route(self, conn, method, path, query, body):
        app = self.app
        if path in ("/", "/index.html"):
            if method != "GET":
                return self._err(conn, "method not allowed", 405)
            return self._respond(conn, 200, "text/html; charset=utf-8", self.index)
        if path == "/favicon.ico":
            return self._respond(conn, 204, "image/x-icon", b"")
        if path.startswith("/api/"):
            try:
                return self.api(conn, method, path, query, body)
            except Exception as e:
                import sys
                sys.print_exception(e)
                return self._err(conn, "internal error: %s" % e, 500)
        return self._err(conn, "not found", 404)

    def _body_json(self, body):
        if not body:
            raise ValueError("empty body")
        d = json.loads(body)
        if not isinstance(d, dict):
            raise ValueError("expected JSON object")
        return d

    def api(self, conn, method, path, query, body):
        app = self.app
        if path == "/api/config" and method == "GET":
            return self._json(conn, app.config)
        if path == "/api/config" and method == "POST":
            cfg = self._body_json(body)
            if not isinstance(cfg.get("lists"), list):
                return self._err(conn, "config without 'lists'")
            if app.save_config(cfg):
                return self._json(conn, {"ok": True})
            return self._err(conn, "save failed", 500)
        if path == "/api/sources" and method == "GET":
            return self._json(conn, {"types": app.source_types(), "schema": app.source_schema()})
        if path == "/api/status" and method == "GET":
            return self._json(conn, app.status())
        if path == "/api/frame" and method == "GET":
            return self._json(conn, app.frame_info())
        if path == "/api/notifications" and method == "GET":
            return self._json(conn, {"items": app.notifications})
        if path == "/api/refresh" and method == "POST":
            app.force_refresh()
            return self._json(conn, {"ok": True})
        if path == "/api/show" and method == "POST":
            d = self._body_json(body)
            ok, msg = app.show(d.get("list", ""))
            return self._json(conn, {"ok": ok, "message": msg})
        if path == "/api/push" and method == "POST":
            d = self._body_json(body)
            ok, msg = app.push(d)
            return self._json(conn, {"ok": ok, "message": msg})
        if path == "/api/wallpaper" and method == "GET":
            # List wallpaper slots present on flash
            import wallpaper
            return self._json(conn, {"slots": wallpaper.list_slots()})
        if path == "/api/wallpaper/image" and method == "GET":
            # Return wallpaper raw data as base64 for preview
            import wallpaper
            import ubinascii
            try:
                slot = int(query.split("slot=")[1].split("&")[0]) if "slot=" in query else 0
            except (ValueError, IndexError):
                slot = 0
            data = wallpaper.load_slot(slot)
            if data is None:
                return self._err(conn, "slot %d empty" % slot, 404)
            b64 = ubinascii.b2a_base64(bytes(data)).decode().strip()
            return self._json(conn, {"slot": slot, "w": 240, "h": 416, "b64": b64})
        if path == "/api/wallpaper" and method == "POST":
            # BMP upload: ?slot=N, body = BMP file (1-bit or 24-bit).
            # The BMP is decoded NOW (one-time) and saved as
            # raw 1-bit (12480 bytes) on flash. During normal
            # operation the device only reads raw bytes.
            import wallpaper
            try:
                slot = int(query.split("slot=")[1].split("&")[0]) if "slot=" in query else 0
            except (ValueError, IndexError):
                slot = 0
            if slot < 0 or slot > 9:
                return self._err(conn, "slot must be 0-9")
            if len(body) < 54:
                return self._err(conn, "body too small to be a BMP")
            gc.collect()
            try:
                raw = wallpaper.decode_bmp(body)
            except ValueError as e:
                return self._err(conn, "invalid BMP: %s" % e)
            except MemoryError:
                gc.collect()
                return self._err(conn, "insufficient memory for decoding")
            try:
                wallpaper.save_slot(slot, raw)
            except OSError as e:
                return self._err(conn, "save failed: %s" % e)
            gc.collect()
            return self._json(conn, {"ok": True, "slot": slot,
                                     "size": len(raw)})
        if path == "/api/wallpaper" and method == "DELETE":
            import wallpaper
            try:
                slot = int(query.split("slot=")[1].split("&")[0]) if "slot=" in query else 0
            except (ValueError, IndexError):
                slot = 0
            ok = wallpaper.delete_slot(slot)
            return self._json(conn, {"ok": ok, "slot": slot})
        if path == "/api/wifi" and method == "POST":
            d = self._body_json(body)
            if not d.get("ssid"):
                return self._err(conn, "missing ssid")
            store.save("wifi.json", {"ssid": d["ssid"],
                                     "pass": d.get("pass", "")})
            self._json(conn, {"ok": True})
            import machine
            import time
            time.sleep(1)
            machine.reset()
        return self._err(conn, "endpoint not found", 404)
