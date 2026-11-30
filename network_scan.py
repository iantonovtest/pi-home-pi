"""Local network scanning + MAC-based device resolution.

Since we can't set static DHCP reservations on the router, devices'
IP addresses can drift over time (as happened with the air purifier).
This module lets any device "find itself" again by MAC address instead
of relying on a fixed IP:

  1. `scan_subnet()` runs a fast, non-root `nmap -sn` ping sweep to wake up
     every host on the LAN, then reads the kernel's ARP/neighbor table
     (`ip neigh`) to get IP<->MAC pairs — no special privileges needed.
  2. `find_ip_by_mac()` looks up the current IP for a given MAC address.

Results are cached briefly so repeated lookups (e.g. several devices all
failing around the same time) don't trigger redundant scans.
"""

import re
import subprocess
import threading
import time

DEFAULT_SUBNET = "192.168.100.0/24"
SCAN_TIMEOUT = 25
CACHE_TTL = 20  # seconds

_lock = threading.Lock()
_cache = {"t": 0, "hosts": []}


def normalize_mac(mac):
    return re.sub(r"[^0-9a-f]", "", mac.lower())


def _run_ping_sweep(subnet):
    try:
        subprocess.run(
            ["nmap", "-sn", subnet],
            capture_output=True,
            text=True,
            timeout=SCAN_TIMEOUT,
        )
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        pass  # even if nmap fails/missing, we still read whatever ARP already has


def _read_arp_table():
    try:
        result = subprocess.run(
            ["ip", "neigh", "show"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return []

    hosts = []
    for line in result.stdout.splitlines():
        # e.g. "192.168.100.64 dev enxb827eb508ddb lladdr 50:ec:50:85:01:9a REACHABLE"
        parts = line.split()
        if len(parts) < 5 or "lladdr" not in parts:
            continue
        ip = parts[0]
        if ":" in ip:
            continue  # skip IPv6 entries
        mac_idx = parts.index("lladdr") + 1
        mac = parts[mac_idx]
        state = parts[-1]
        if state in ("FAILED", "INCOMPLETE"):
            continue
        hosts.append({"ip": ip, "mac": mac})
    return hosts


def scan_subnet(subnet=DEFAULT_SUBNET, force=False):
    """Returns [{"ip": ..., "mac": ...}, ...] for all currently-known hosts
    on the subnet. Cached for CACHE_TTL seconds unless force=True.
    """
    with _lock:
        if not force and (time.time() - _cache["t"]) < CACHE_TTL:
            return list(_cache["hosts"])

        _run_ping_sweep(subnet)
        hosts = _read_arp_table()
        _cache["t"] = time.time()
        _cache["hosts"] = hosts
        return list(hosts)


def find_ip_by_mac(mac, subnet=DEFAULT_SUBNET, force=False):
    """Returns the current IP for a MAC address, or None if not found."""
    if not mac:
        return None
    target = normalize_mac(mac)
    hosts = scan_subnet(subnet, force=force)
    for host in hosts:
        if normalize_mac(host["mac"]) == target:
            return host["ip"]

    # Not found in cache; force a fresh scan once before giving up (handles
    # the case where the cache was populated before the device came back up).
    if not force:
        hosts = scan_subnet(subnet, force=True)
        for host in hosts:
            if normalize_mac(host["mac"]) == target:
                return host["ip"]
    return None
