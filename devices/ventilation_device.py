"""Custom ventilation controller device (your own JSON API device, e.g. on
192.168.100.49). Talks to:

  GET  /api/status    -> live status JSON, includes "fanOn", "speedHigh", "mode", etc.
  GET  /api/settings   -> current settings
  POST /api/settings   -> update settings (partial JSON body)
  POST /api/control    -> { "mode": "manual"|"auto", "fanOn": bool, "speedHigh": bool }

Turning the device "on"/"off" via the generic Device interface switches it
into manual mode and sets fanOn accordingly. Switching back to automatic
humidity/light control is exposed via set_auto().

Config fields (in config.json):
  "base_url": "http://192.168.100.49"
  "speed_high": false   (optional: whether turn_on() requests high speed)
  "mac": "CC:50:E3:4B:C7:64"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import time

import requests

from .base import Device, _log_device_call


class VentilationDevice(Device):
    card_type = "advanced"
    supports_mode = True

    def __init__(self, device_id, name, base_url, speed_high=False, timeout=3, **config):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.speed_high = speed_high
        self.timeout = timeout

    def _get(self, path):
        def do_request():
            resp = requests.get(self.base_url + path, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        return self.request_with_reresolve(do_request, requests.RequestException)

    def _post_control(self, body):
        def do_request():
            resp = requests.post(
                self.base_url + "/api/control",
                json=body,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return resp.json()
        return self.request_with_reresolve(do_request, requests.RequestException)

    @_log_device_call("turn_on")
    def turn_on(self):
        self._post_control({"mode": "manual", "fanOn": True, "speedHigh": self.speed_high})

    @_log_device_call("turn_off")
    def turn_off(self):
        self._post_control({"mode": "manual", "fanOn": False, "speedHigh": self.speed_high})

    @_log_device_call("auto")
    def set_auto(self):
        """Hand control back to the device's own humidity/light logic."""
        self._post_control({"mode": "auto"})

    @_log_device_call("mode")
    def set_mode(self, mode, speed_high=None, fan_on=None):
        """mode: "auto" or "manual". speed_high/fan_on are only meaningful
        (and optional) when switching to "manual".
        """
        body = {"mode": mode}
        if mode == "manual":
            body["fanOn"] = self.is_on() if fan_on is None else fan_on
            body["speedHigh"] = self.speed_high if speed_high is None else speed_high
        return self._post_control(body)

    def is_on(self):
        try:
            return bool(self._get("/api/status").get("fanOn", False))
        except requests.RequestException:
            return False

    def get_status(self):
        """Full raw status dict (temp, humidity, mode, off-cycle info, etc.)."""
        try:
            return self._get("/api/status")
        except requests.RequestException:
            return {}

    def get_settings(self):
        try:
            return self._get("/api/settings")
        except requests.RequestException:
            return {}

    @_log_device_call("settings")
    def update_settings(self, **settings):
        def do_request():
            resp = requests.post(
                self.base_url + "/api/settings",
                json=settings,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return resp.json()
        return self.request_with_reresolve(do_request, requests.RequestException)

    def extended_status(self):
        """Adds ventilation-specific fields to the status dict."""
        raw = self.get_status()
        return {
            "mode": raw.get("mode"),
            "speedHigh": raw.get("speedHigh"),
            "temperatureC": raw.get("temperatureC"),
            "humidityPct": raw.get("humidityPct"),
            "inOffCycle": raw.get("inOffCycle"),
            "offCycleRemainingMin": raw.get("offCycleRemainingMin"),
            "fanRuntimeMin": raw.get("fanRuntimeMin"),
        }

    def get_temp_history(self):
        """Fetches the device's own on-board 24h temperature history buffer
        (up to 1440 samples at a 60s interval, oldest first). The device
        only reports the sample interval + count, not absolute timestamps,
        so we reconstruct them assuming the last sample is "now".
        """
        try:
            data = self._get("/api/history")
        except requests.RequestException:
            return []
        temps = data.get("temp") or []
        interval = data.get("intervalSec") or 60
        count = len(temps)
        now = int(time.time())
        return [
            {"t": now - (count - 1 - i) * interval, "v": v}
            for i, v in enumerate(temps)
            if v is not None
        ]
