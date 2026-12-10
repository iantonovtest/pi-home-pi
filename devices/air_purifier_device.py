"""Xiaomi/Mi Air Purifier driver, using the local miIO/MIoT protocol via the
python-miio library. Requires:
  pip install python-miio   (already installed in this project's venv)

Getting the token: see README.md "Adding an Air Purifier / Xiaomi devices"
section — it requires extracting the device token from your Xiaomi account
(the token_extractor.py tool with QR login is the easiest route).

Config fields (in config.json):
  "ip": "192.168.100.5"
  "token": "<32-char device token>"
  "mac": "50:EC:50:85:01:9A"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import time

from miio import AirPurifierMiot
from miio.exceptions import DeviceException
from miio.integrations.airpurifier.zhimi.airpurifier_miot import (
    LedBrightness,
    OperationMode,
)

from .base import Device, _log_device_call

MODE_TO_ENUM = {
    "auto": OperationMode.Auto,
    "silent": OperationMode.Silent,
    "favorite": OperationMode.Favorite,
    "fan": OperationMode.Fan,
}
ENUM_TO_MODE = {v: k for k, v in MODE_TO_ENUM.items()}


class AirPurifierUnavailable(Exception):
    """Raised by apply() when the device couldn't be reached, so the API
    route can return a clear error instead of a raw 500 traceback.
    """


class AirPurifierDevice(Device):
    card_type = "airpurifier"

    # A single failed poll over Wi-Fi is common and shouldn't make the whole
    # card look "off" with every control disabled. Retry briefly, and if it
    # still fails, keep showing the last-known values with an "unreachable"
    # flag rather than wiping mode/aqi/etc. back to defaults.
    RETRY_ATTEMPTS = 2
    RETRY_DELAY = 0.4

    def __init__(self, device_id, name, ip, token, timeout=3, **config):
        super().__init__(device_id, name, ip=ip, **config)
        self._token = token
        self._timeout = timeout
        self._ip = self.load_persisted_ip(ip)
        self._device = AirPurifierMiot(self._ip, token, timeout=timeout)
        self._last_status = None  # cached last-known-good status dict

    def apply_resolved_ip(self, new_ip):
        self._ip = new_ip
        self._device = AirPurifierMiot(new_ip, self._token, timeout=self._timeout)

    def _status_with_retry(self):
        last_exc = None
        for attempt in range(self.RETRY_ATTEMPTS):
            try:
                return self._device.status()
            except DeviceException as exc:
                last_exc = exc
                if attempt < self.RETRY_ATTEMPTS - 1:
                    time.sleep(self.RETRY_DELAY)
        # All retries failed: see if the device moved to a new IP (DHCP).
        if self.try_reresolve_ip(self._ip):
            try:
                return self._device.status()
            except DeviceException as exc:
                last_exc = exc
        raise last_exc

    @_log_device_call("turn_on")
    def turn_on(self):
        try:
            self._device.on()
        except DeviceException as exc:
            if self.try_reresolve_ip(self._ip):
                self._device.on()
            else:
                raise AirPurifierUnavailable(str(exc)) from exc

    @_log_device_call("turn_off")
    def turn_off(self):
        try:
            self._device.off()
        except DeviceException as exc:
            if self.try_reresolve_ip(self._ip):
                self._device.off()
            else:
                raise AirPurifierUnavailable(str(exc)) from exc

    def is_on(self):
        try:
            return self._status_with_retry().power == "on"
        except DeviceException:
            return bool(self._last_status and self._last_status.get("on"))

    @_log_device_call("apply")
    def apply(self, pow=None, mode=None, favorite_level=None, led=None, buzzer=None, child_lock=None):
        """Partial-update style control, matching the pattern used by the
        other "advanced" devices in this project.
        """
        def _do_apply():
            if pow is not None:
                self._device.on() if pow else self._device.off()
            if mode is not None and mode in MODE_TO_ENUM:
                self._device.set_mode(MODE_TO_ENUM[mode])
            if favorite_level is not None:
                self._device.set_favorite_level(int(favorite_level))
            if led is not None:
                self._device.set_led(bool(led))
            if buzzer is not None:
                self._device.set_buzzer(bool(buzzer))
            if child_lock is not None:
                self._device.set_child_lock(bool(child_lock))

        try:
            _do_apply()
        except DeviceException as exc:
            if self.try_reresolve_ip(self._ip):
                try:
                    _do_apply()
                    return
                except DeviceException as exc2:
                    exc = exc2
            raise AirPurifierUnavailable(
                f"could not reach air purifier at {self._ip}: {exc}"
            ) from exc

    def status(self):
        """Overridden (rather than relying on the base class's is_on() +
        extended_status() combo) so we only make ONE slow miIO round-trip
        per poll instead of two.

        On failure (after retrying, including a MAC-based re-resolve if the
        IP moved), returns the last-known-good values with "online": False,
        instead of collapsing everything to "off" — a transient Wi-Fi hiccup
        shouldn't look like you've lost control of the device or make its
        mode/fan controls go disabled.
        """
        try:
            s = self._status_with_retry()
        except DeviceException:
            if self._last_status is not None:
                stale = dict(self._last_status)
                stale["online"] = False
                return stale
            return {
                "id": self.id,
                "name": self.name,
                "on": False,
                "online": False,
                "cardType": self.card_type,
                "mac": self.mac,
                "supportsMode": self.supports_mode,
            }

        result = {
            "id": self.id,
            "name": self.name,
            "on": s.power == "on",
            "online": True,
            "cardType": self.card_type,
            "mac": self.mac,
            "supportsMode": self.supports_mode,
            "mode": ENUM_TO_MODE.get(s.mode, "auto"),
            "aqi": s.aqi,
            "averageAqi": s.average_aqi,
            "temperature": s.temperature,
            "humidity": s.humidity,
            "motorSpeed": s.motor_speed,
            "favoriteLevel": s.favorite_level,
            "favoriteRpm": s.favorite_rpm,
            "filterLifeRemainingPct": s.filter_life_remaining,
            "filterHoursUsed": s.filter_hours_used,
            "led": s.led,
            "ledBrightness": s.led_brightness.name if isinstance(s.led_brightness, LedBrightness) else None,
            "buzzer": s.buzzer,
            "childLock": s.child_lock,
        }
        self._last_status = result
        return result

