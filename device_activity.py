"""In-memory activity log for device API calls and background polls."""

import threading
import time
from collections import deque

_MAX_ENTRIES = 300
_lock = threading.Lock()
_entries = deque(maxlen=_MAX_ENTRIES)


def record(device_id, action, detail="", ok=True, error=None):
    entry = {
        "ts": time.time(),
        "deviceId": device_id,
        "action": action,
        "detail": detail,
        "ok": bool(ok),
        "error": error,
    }
    with _lock:
        _entries.append(entry)
    return entry


def entries(since=None, limit=100):
    """Return newest-last entries after ``since`` (exclusive timestamp)."""
    limit = max(1, min(int(limit or 100), _MAX_ENTRIES))
    with _lock:
        items = list(_entries)
    if since is not None:
        items = [e for e in items if e["ts"] > float(since)]
    return items[-limit:]