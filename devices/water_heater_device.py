"""Water heater controller (NodeMCU/ESP8266) driver.

Hysteresis thermostat driving an SSR from a DS18B20 sensor, with slow PWM
support. Talks to the device's JSON REST API.

Config fields (in config.json):
  "base_url": "http://192.168.100.55"
  "mac": "CC:50:E3:0F:08:23"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import requests

from .base import Device

try:
    import store
except Exception:  # pragma: no cover
    store = None


def _to_bool(value):
    return str(value).lower() in ("1", "true", "on", "yes")


class WaterHeaterDevice(Device):
    card_type = "waterheater"

    def __init__(self, device_id, name, base_url, timeout=4, **config):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.timeout = timeout

    def _get_status(self):
        def do_request():
            resp = requests.get(self.base_url + "/api/status", timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        return self.request_with_reresolve(do_request, requests.RequestException)

    def _set(self, **params):
        def do_request():
            resp = requests.get(self.base_url + "/api/set", params=params, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        return self.request_with_reresolve(do_request, requests.RequestException)

    # "on" here reflects whether the heater is enabled (calling-for-heat logic).
    def is_on(self):
        try:
            return bool(self._get_status().get("enabled"))
        except requests.RequestException:
            return False

    def turn_on(self):
        self._set(enabled=1)

    def turn_off(self):
        self._set(enabled=0)

    def apply(self, enabled=None, setpoint=None, hysteresis=None,
              use_schedule=None, pwm=None, pwm_on=None, pwm_off=None):
        params = {}
        if enabled is not None:
            params["enabled"] = 1 if _to_bool(enabled) else 0
        if setpoint is not None:
            params["setpoint"] = float(setpoint)
        if hysteresis is not None:
            params["hysteresis"] = float(hysteresis)
        if use_schedule is not None:
            params["useSchedule"] = 1 if _to_bool(use_schedule) else 0
        if pwm is not None:
            params["pwm"] = 1 if _to_bool(pwm) else 0
        if pwm_on is not None:
            params["pwmOn"] = int(pwm_on)
        if pwm_off is not None:
            params["pwmOff"] = int(pwm_off)
        if params:
            return self._set(**params)
        return self._get_status()

    def status(self):
        base = {
            "id": self.id,
            "name": self.name,
            "cardType": self.card_type,
            "mac": self.mac,
            "supportsMode": self.supports_mode,
        }
        try:
            s = self._get_status()
        except requests.RequestException:
            base["on"] = False
            base["online"] = False
            return base

        pwm_on = s.get("pwmOnSec")
        pwm_off = s.get("pwmOffSec")
        duty = None
        if pwm_on is not None and pwm_off is not None and (pwm_on + pwm_off) > 0:
            duty = round(pwm_on / (pwm_on + pwm_off) * 100)

        base.update({
            "on": bool(s.get("enabled")),
            "online": True,
            "tempC": s.get("tempC"),
            "setpoint": s.get("setpoint"),
            "effSetpoint": s.get("effSetpoint"),
            "hysteresis": s.get("hysteresis"),
            "enabled": s.get("enabled"),
            "effEnabled": s.get("effEnabled"),
            "heaterOn": s.get("heaterOn"),
            "callingForHeat": s.get("callingForHeat"),
            "useSchedule": s.get("useSchedule"),
            "activeSlot": s.get("activeSlot"),
            "pwmEnabled": s.get("pwmEnabled"),
            "pwmOnSec": pwm_on,
            "pwmOffSec": pwm_off,
            "pwmDutyPct": duty,
            "sensorFault": s.get("sensorFault"),
            "safetyTrip": s.get("safetyTrip"),
            "safetyMaxC": s.get("safetyMaxC"),
            "time": s.get("time"),
        })
        return base

    def get_history(self):
        """Reconstructs the chart series (temp, setpoint, heating-on) from the
        central store's samples over the last 24h.
        """
        if store is None:
            return []
        series = store.get_device_series(self.id, since_seconds=24 * 3600)
        temps = {p["t"]: p["v"] for p in series.get("tempC", [])}
        sps = {p["t"]: p["v"] for p in series.get("effSetpoint", [])}
        ons = {p["t"]: p["v"] for p in series.get("heaterOn", [])}
        out = []
        for t in sorted(set(temps) | set(sps) | set(ons)):
            out.append({
                "t": t,
                "temp": temps.get(t),
                "sp": sps.get(t),
                "on": 1 if ons.get(t) else 0,
            })
        return out

    def get_usage_history(self):
        """Fetches the heater's own usage history from the controller.

        The controller reports a per-day summary like:
          [{"daysAgo": 0, "onSeconds": 168, "kWh": 0.150}, ...]
        """
        try:
            resp = requests.get(self.base_url + "/api/history", timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException:
            return []
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("history"), list):
            return data["history"]
        return []
