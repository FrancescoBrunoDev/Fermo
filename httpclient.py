# Minimal HTTP client (GET) for MicroPython: http and https without
# certificate verification (LAN servers have no issues; for cloud services
# the compromise is accepted, data read is read-only).
# Returns (status, body_bytes); raises OSError on network errors.

import gc
import socket
import time

MAX_BODY = 2 * 1024 * 1024   # 2 MB: enough for 480x800 24-bit BMP (~1.15 MB)
_UA = "Fermo/1.0 (MicroPython)"

_IP_CACHE = {}  # host -> ip: last successfully resolved addresses


def _parse_url(url):
    tls = False
    if url.startswith("https://"):
        tls, rest = True, url[8:]
    elif url.startswith("http://"):
        rest = url[7:]
    else:
        rest = url
    if "/" in rest:
        host, path = rest.split("/", 1)
        path = "/" + path
    else:
        host, path = rest, "/"
    port = 443 if tls else 80
    if ":" in host:
        host, p = host.rsplit(":", 1)
        port = int(p)
    return host, port, path, tls


def _open(host, port, timeout):
    family = None
    addr = None
    err = None
    try:
        infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        family = infos[0][0]
        addr = infos[0][4]
        _IP_CACHE[host] = addr[0]              # only IP: the port
    except Exception as e:                     # changes per call
        err = e
        ip = _IP_CACHE.get(host)               # DNS down or negative
        if ip:                                 # response (lwIP caches the
            family = socket.AF_INET            # failure): use last-good
            addr = (ip, port)
    if addr is None:
        raise err
    s = socket.socket(family, socket.SOCK_STREAM)   # family int from getaddrinfo
    s.settimeout(timeout)
    s.connect(addr)                                  # sockaddr (ip, port)
    return s


def warm(hosts):
    """Pre-resolve hosts at boot and populate the IP cache.

    Router DNS sometimes loses the first queries after wifi
    association and lwIP stores the failure: from that moment every
    getaddrinfo for that name fails until reset. By retrying address
    resolution a few seconds before the loop starts, the device stays
    autonomous even if DNS misbehaves."""
    for h in hosts:
        for i in range(4):
            try:
                infos = socket.getaddrinfo(h, 80, 0, socket.SOCK_STREAM)
                _IP_CACHE[h] = infos[0][4][0]     # only IP address
                break
            except Exception:
                time.sleep_ms(2500 if i else 800)


def _wrap_tls(s, host):
    """TLS with SNI: without server_hostname the ClientHello starts without
    the SNI extension and Cloudflare (opencode.ai) closes with fatal alert,
    while other fronts (GitHub/Fastly) serve a default certificate
    and work anyway."""
    gc.collect()
    import ssl
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.verify_mode = ssl.CERT_NONE
        return ctx.wrap_socket(s, server_hostname=host)
    except (AttributeError, TypeError):
        return ssl.wrap_socket(s, cert_reqs=ssl.CERT_NONE, server_hostname=host)


def _dechunk(body):
    out = b""
    i = 0
    while True:
        j = body.find(b"\r\n", i)
        if j < 0:
            break
        try:
            n = int(body[i:j].split(b";")[0], 16)
        except ValueError:
            return body  # was not chunked
        i = j + 2
        if n == 0:
            break
        out += body[i:i + n]
        i += n + 2
        if len(out) > MAX_BODY:
            break
    return out


def _read_response(s, method="GET", feed=None):
    # bytearray + extend: amortized O(n). With bytes += chunk it would be
    # O(n^2): for a 1 MB BMP with 4 KB chunks that's ~256 progressive
    # copies of the buffer (~150 MB of memcpy).
    # feed: callback called on each chunk (e.g. wdt.feed to avoid
    # watchdog trigger during slow downloads).
    buf = bytearray()
    while True:
        if feed:
            feed()
        try:
            chunk = s.recv(4096)
        except OSError:
            break
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_BODY + 2048:
            break
    s.close()
    if b"\r\n\r\n" not in buf:
        raise OSError("response without header/body")
    idx = buf.find(b"\r\n\r\n")
    head = bytes(buf[:idx])
    body = bytes(buf[idx + 4:])
    lines = head.split(b"\r\n")
    try:
        status = int(lines[0].split()[1])
    except (ValueError, IndexError):
        status = 0
    headers = {}
    for ln in lines[1:]:
        if b":" in ln:
            k, v = ln.split(b":", 1)
            headers[k.decode().strip().lower()] = v.decode().strip()
    if "chunked" in headers.get("transfer-encoding", ""):
        body = _dechunk(body)
    return status, headers, body


def get(url, headers=None, timeout=10, _depth=0, feed=None):
    """GET with 1 redirect. headers: dict (e.g. {"Authorization": "Bearer x"}).
    feed: callback called during download (e.g. wdt.feed)."""
    host, port, path, tls = _parse_url(url)
    s = _open(host, port, timeout)
    if tls:
        s = _wrap_tls(s, host)
    req = "GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: %s\r\nAccept: application/json,text/*,*/*\r\nConnection: close\r\n" % (path, host, _UA)
    for k, v in (headers or {}).items():
        req += "%s: %s\r\n" % (k, v)
    s.send(req + "\r\n")
    status, rheaders, body = _read_response(s, feed=feed)
    if status in (301, 302, 303, 307, 308) and "location" in rheaders and _depth < 2:
        loc = rheaders["location"]
        if loc.startswith("/"):
            loc = ("https://" if tls else "http://") + host + loc
        return get(loc, headers=headers, timeout=timeout, _depth=_depth + 1, feed=feed)
    return status, body


def get_json(url, headers=None, timeout=10):
    """GET that parses body as JSON. Raises ValueError on non-JSON body."""
    import json
    status, body = get(url, headers=headers, timeout=timeout)
    return status, json.loads(body)
