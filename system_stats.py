"""Lightweight system metrics for the DSI display.

Only stdlib / Linux procfs and sysfs are used so the Raspberry Pi does not
need psutil or another dependency.
"""

import os
import re
import socket
import time


_SECTOR_SIZE = 512
_last_cpu = None
_last_io = None


def _read_int(path):
    with open(path, "r", encoding="utf-8") as f:
        return int(f.read().strip())


def _cpu_sample():
    with open("/proc/stat", "r", encoding="utf-8") as f:
        first = f.readline()
    values = [int(x) for x in first.split()[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    return time.monotonic(), total, idle


def _cpu_percent():
    global _last_cpu
    now, total, idle = _cpu_sample()
    if _last_cpu is None:
        _last_cpu = (now, total, idle)
        return None
    prev_now, prev_total, prev_idle = _last_cpu
    _last_cpu = (now, total, idle)
    dt = total - prev_total
    di = idle - prev_idle
    if dt <= 0:
        return 0.0
    return round(max(0.0, min(100.0, 100.0 * (1.0 - di / dt))), 1)


def _cpu_temp():
    path = "/sys/class/thermal/thermal_zone0/temp"
    return round(_read_int(path) / 1000.0, 1)


def _memory():
    data = {}
    with open("/proc/meminfo", "r", encoding="utf-8") as f:
        for line in f:
            key, value = line.split(":", 1)
            data[key] = int(value.strip().split()[0]) * 1024
    total = data.get("MemTotal", 0)
    available = data.get("MemAvailable", 0)
    used = total - available if total else 0
    return {
        "total": total,
        "used": used,
        "available": available,
        "percent": round(100.0 * used / total, 1) if total else None,
    }


def _disk():
    st = os.statvfs("/")
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    used = total - free
    return {
        "total": total,
        "used": used,
        "free": free,
        "percent": round(100.0 * used / total, 1) if total else None,
    }


def _disk_io():
    # The Pi's SD card is normally mmcblk0. Keep this tolerant to kernels
    # that expose it as mmcblk0 instead of a separate device.
    with open("/proc/diskstats", "r", encoding="utf-8") as f:
        for line in f:
            fields = line.split()
            if len(fields) > 9 and fields[2] == "mmcblk0":
                read_bytes = int(fields[5]) * _SECTOR_SIZE
                write_bytes = int(fields[9]) * _SECTOR_SIZE
                break
        else:
            read_bytes = write_bytes = 0

    # Activity over the interval since the previous call, in KiB/s.
    global _last_io
    now = time.monotonic()
    read_kbps = write_kbps = None
    if _last_io is not None:
        prev_now, prev_read, prev_write = _last_io
        dt = now - prev_now
        if dt > 0:
            read_kbps = round(max(0, read_bytes - prev_read) / dt / 1024.0, 1)
            write_kbps = round(max(0, write_bytes - prev_write) / dt / 1024.0, 1)
    _last_io = (now, read_bytes, write_bytes)

    return {
        "readBytes": read_bytes,
        "writeBytes": write_bytes,
        "readKbps": read_kbps,
        "writeKbps": write_kbps,
    }


def _ip_address():
    # A connected UDP socket does not send packets; connect() only selects
    # the outgoing interface and avoids the deprecated socket.gethostbyname().
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "offline"
    finally:
        s.close()


def get_metrics():
    cpu = _cpu_percent()
    memory = _memory()
    disk = _disk()
    io = _disk_io()
    return {
        "cpuPercent": cpu,
        "cpuTempC": _cpu_temp(),
        "ipAddress": _ip_address(),
        "hostname": socket.gethostname(),
        "memory": memory,
        "disk": disk,
        "diskIo": io,
        "timestamp": time.time(),
    }