"""Base class that every device driver must implement.

To add a new device type:
1. Create a new file in devices/, e.g. devices/my_device.py
2. Subclass Device and implement turn_on(), turn_off(), is_on()
3. Register the class in devices/__init__.py's DEVICE_TYPES dict
4. Add an entry to config.json referencing the type name
"""

import errno
import time
from functools import wraps
from urllib.parse import urlsplit, urlunsplit

import device_activity
import network_scan
import store

# errno values that mean "the host is offline / unreachable" (immediate ICMP
# rejects) as opposed to "connection refused / timed out". A MAC re-resolve can
# never find a host that's down, so the expensive subnet scan is skipped for
# these and the device is reported offline immediately instead of stalling every
# poll by ~2-3 s (the cost of an nmap ping-sweep).
# NOTE: errno.ENOTREACH (113, "No route to host") is not a named constant in
# Python's errno module, so it is hardcoded; ENETUNREACH (101) is.
_ENOTREACH = 113
_HARD_OFFLINE_ERRNOS = frozenset({_ENOTREACH, errno.ENETUNREACH})


def _is_hard_offline(exc):
    """True if `exc` or any exception in its cause/context chain carries a
    no-route-to-host (113) / network-unreachable (101) errno — i.e. the device
    is offline rather than relocated or merely slow."""
    seen = set()
    cur = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        err = getattr(cur, "errno", None)
        if err is not None and err in _HARD_OFFLINE_ERRNOS:
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def replace_host_in_url(url, new_ip):
    """Swaps the host in a "http://old-ip:port/path" URL for a new IP,
    keeping the port/path/scheme intact. Used by HTTP-based drivers'
    apply_resolved_ip() implementations.
    """
    parts = urlsplit(url)
    port = f":{parts.port}" if parts.port else ""
    new_netloc = f"{new_ip}{port}"
    return urlunsplit((parts.scheme, new_netloc, parts.path, parts.query, parts.fragment))


def _safe_detail(value):
    """Keep display details short and never expose credentials or URLs."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple, set, dict)):
        return str(len(value)) + " items"
    text = str(value).strip()
    if len(text) > 80:
        text = text[:77] + "..."
    return text


def _command_details(name, args, kwargs):
    """Build a compact, credential-free detail string for an API call."""
    sensitive = {"token", "psk", "password", "pass", "auth", "secret", "key", "url", "uri"}
    parts = []
    for key, value in kwargs.items():
        if key not in sensitive:
            parts.append(f"{key}={_safe_detail(value)}")
    for value in args:
        parts.append(_safe_detail(value))
    return ", ".join(p for p in parts if p)


def _log_device_call(action):
    """Decorates device operations so all dashboard and automation calls appear
    in the DSI display log. Poll/status methods are deliberately not wrapped."""
    def decorator(method):
        @wraps(method)
        def wrapper(self, *args, **kwargs):
            detail = _command_details(action, args, kwargs)
            try:
                result = method(self, *args, **kwargs)
            except Exception as exc:
                device_activity.record(
                    self.id, action, detail, ok=False, error=type(exc).__name__)
                raise
            device_activity.record(self.id, action, detail, ok=True)
            return result
        return wrapper
    return decorator


class Device:
    # Override in subclasses that support extra capabilities. The frontend
    # uses this to decide which card layout to render for a device.
    card_type = "simple"  # "simple" (name + on/off toggle) or "advanced"

    # Whether set_mode() is implemented (auto/manual style devices).
    supports_mode = False

    # Whether apply() (AC-style pow/mode/temp/fan control) is implemented.
    is_aircon = False

    # Whether send_command() (IRCC-style remote button presses) is implemented.
    is_remote = False

    # Minimum seconds between automatic re-resolve attempts, so a device
    # that's genuinely offline (not just moved) doesn't get hammered with
    # network scans on every failed poll.
    RESOLVE_COOLDOWN = 30

    def __init__(self, device_id: str, name: str, **config):
        self.id = device_id
        self.name = name
        self.config = config
        self.mac = config.get("mac")
        self._last_resolve_attempt = 0

    @_log_device_call("turn_on")
    def turn_on(self):
        raise NotImplementedError

    @_log_device_call("turn_off")
    def turn_off(self):
        raise NotImplementedError

    def is_on(self) -> bool:
        raise NotImplementedError

    @_log_device_call("toggle")
    def toggle(self):
        if self.is_on():
            self.turn_off()
        else:
            self.turn_on()

    def set_mode(self, mode, **kwargs):
        """Override in subclasses with supports_mode = True.
        `mode` is typically "auto" or "manual"; kwargs are device-specific
        (e.g. speed_high=True).
        """
        raise NotImplementedError

    @_log_device_call("send_command")
    def send_command(self, command):
        """Override in subclasses with is_remote = True. Sends a named
        remote-control button press (e.g. "Home", "VolumeUp", "Up").
        """
        raise NotImplementedError

    def extended_status(self):
        """Override to add extra fields (sensor readings, mode, etc.) to
        the status dict returned to the frontend.
        """
        return {}

    def status(self):
        base = {
            "id": self.id,
            "name": self.name,
            "on": self.is_on(),
            "cardType": self.card_type,
            "supportsMode": self.supports_mode,
            "mac": self.mac,
        }
        base.update(self.extended_status())
        return base

    # ---------- MAC-based IP self-healing ----------
    # Since we can't rely on static DHCP reservations, a device's IP can
    # drift. Any driver with a known MAC address (config field "mac") can
    # call try_reresolve_ip() when a connection fails; it looks up the
    # device's current IP by MAC (via network_scan) and, if different from
    # what we have on file, calls apply_resolved_ip(new_ip) (which the
    # subclass overrides to actually rebuild its connection) and persists
    # the new IP so it survives restarts.

    def _stored_ip_key(self):
        return f"resolved_ip:{self.id}"

    def load_persisted_ip(self, fallback_ip):
        """Call during __init__: returns the last known-good IP for this
        device (from a previous auto-heal), or the config-provided fallback
        if we've never had to re-resolve it.
        """
        return store.get_setting(self._stored_ip_key(), fallback_ip)

    def try_reresolve_ip(self, current_ip):
        """Attempts to find this device's current IP via its MAC address.
        Returns the new IP if found and different from current_ip (and
        applies + persists it), otherwise None.
        Rate-limited by RESOLVE_COOLDOWN so a truly-offline device doesn't
        trigger a network scan on every single failed request.
        """
        if not self.mac:
            return None
        now = time.time()
        if now - self._last_resolve_attempt < self.RESOLVE_COOLDOWN:
            return None
        self._last_resolve_attempt = now

        new_ip = network_scan.find_ip_by_mac(self.mac, force=True)
        if not new_ip or new_ip == current_ip:
            return None

        print(f"[{self.id}] IP changed: {current_ip} -> {new_ip} (resolved via MAC {self.mac})")
        self.apply_resolved_ip(new_ip)
        store.set_setting(self._stored_ip_key(), new_ip)
        return new_ip

    def apply_resolved_ip(self, new_ip):
        """Rebuilds whatever internal connection object/URL uses the
        device's IP. The default handles the common case of an HTTP-based
        driver that stores a "http://ip:port/..." string in self.base_url
        (set up via init_http_base_url() below). Drivers with a different
        connection style (e.g. python-miio's self._device.ip) override this.
        """
        if hasattr(self, "base_url"):
            self.base_url = replace_host_in_url(self.base_url, new_ip)
        else:
            raise NotImplementedError(
                f"{type(self).__name__} has a 'mac' configured but doesn't "
                "implement apply_resolved_ip() for IP self-healing"
            )

    def init_http_base_url(self, base_url):
        """Call during __init__ instead of setting self.base_url directly:
        resolves to the last known-good IP (if we've had to auto-heal this
        device before) and returns the ready-to-use base_url string.
        """
        parts = urlsplit(base_url)
        initial_ip = parts.hostname
        current_ip = self.load_persisted_ip(initial_ip)
        if current_ip and current_ip != initial_ip:
            return replace_host_in_url(base_url, current_ip)
        return base_url.rstrip("/")

    def current_ip(self):
        """Best-effort extraction of the IP currently in use, for passing
        to try_reresolve_ip(). Works for the common self.base_url case.
        """
        if hasattr(self, "base_url"):
            return urlsplit(self.base_url).hostname
        return None

    def request_with_reresolve(self, request_fn, exceptions):
        """Runs request_fn() (a zero-arg callable making the HTTP/protocol
        call). If it raises one of `exceptions`, attempts a MAC-based
        re-resolve and retries once before giving up.

        Hard "offline" errors (no route to host / network unreachable) are
        raised immediately WITHOUT a re-resolve: they mean the device is down
        rather than relocated, so the MAC lookup (a ~2.4 s nmap ping-sweep of
        the whole subnet) can never succeed and would only stall every poll
        while the device is offline.
        """
        try:
            return request_fn()
        except exceptions as exc:
            if _is_hard_offline(exc):
                raise
            if self.try_reresolve_ip(self.current_ip()):
                return request_fn()
            raise
