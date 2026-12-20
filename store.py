# JSON storage on flash (littlefs) with best-effort atomic write.
# save(): writes to .tmp file then renames; if rename is not supported
# falls back to direct write (rare loss on mid-write blackout).

import json
import os


def load(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def save(path, data):
    tmp = path + ".tmp"
    s = json.dumps(data)
    try:
        with open(tmp, "w") as f:
            f.write(s)
        try:
            os.rename(tmp, path)
            return True
        except Exception:
            with open(path, "w") as f:
                f.write(s)
            os.remove(tmp)
            return True
    except Exception as e:
        print("store: save error", path, e)
        return False


def exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False
