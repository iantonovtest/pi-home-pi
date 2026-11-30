"""Shelly EM (Gen1) energy meter driver.

A monitoring-only device: it reports power/voltage/energy per metering
channel. The Shelly EM also has a relay, but for a power meter we treat
it as a sensor and don't expose control by default.

Gen1 HTTP API:
  GET /status  ->  JSON with "emeters": [{power, reactive, voltage, total, ...}]
                   ("total" is cumulative Wh)

Config fields (in config.json):
  "base_url": "http://192.168.100.6"
  "mac": "24:4C:AB:41:7B:61"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import time
import requests

from .base import Device


class ShellyEmDevice(Device):
    card_type = "powermeter"

    # Keep a rolling buffer of recent total-power samples so the card can
    # draw a bar chart (the Shelly EM itself doesn't store history).
    HISTORY_MAX = 60

    def __init__(self, device_id, name, base_url, timeout=4, **config):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.timeout = timeout
        self._history = []  # list of {"t": epoch, "power": watts}

    def _get_status(self):
        def do_request():
            resp = requests.get(self.base_url + "/status", timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        return self.request_with_reresolve(do_request, requests.RequestException)

    # A power meter has no on/off; report "on" as reachable/online.
    def is_on(self):
        try:
            self._get_status()
            return True
        except requests.RequestException:
            return False

    def turn_on(self):
        pass

    def turn_off(self):
        pass

    def status(self):
        base = {
            "id": self.id,
            "name": self.name,
            "cardType": self.card_type,
            "mac": self.mac,
            "supportsMode": self.supports_mode,
        }
        try:
            data = self._get_status()
        except requests.RequestException:
            base["on"] = False
            return base

        base["on"] = True
        channels = []
        total_wh_sum = 0
        for idx, em in enumerate(data.get("emeters", [])):
            if not em.get("is_valid", True):
                continue
            total_wh = em.get("total")
            if total_wh is not None:
                total_wh_sum += total_wh
            channels.append({
                "index": idx,
                "power": em.get("power"),
                "reactive": em.get("reactive"),
                "voltage": em.get("voltage"),
                "totalKwh": round(total_wh / 1000, 2) if total_wh is not None else None,
                "totalReturnedKwh": round(em.get("total_returned", 0) / 1000, 2),
            })
        base["channels"] = channels

        # Convenience aggregates across all channels.
        total_power = sum(c["power"] for c in channels if c.get("power") is not None)
        base["totalPower"] = round(total_power, 1)
        base["totalEnergyKwh"] = round(total_wh_sum / 1000, 3)

        # Record into rolling history and expose it for the chart.
        self._history.append({"t": int(time.time()), "power": round(total_power, 1)})
        if len(self._history) > self.HISTORY_MAX:
            self._history = self._history[-self.HISTORY_MAX:]
        base["history"] = list(self._history)

        return base
