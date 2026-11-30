"""HTTP-controlled device, e.g. Tasmota, Shelly, or any smart plug with a
simple HTTP on/off/status API. Adjust the URL templates to match your
device's firmware.

Config fields (in config.json):
  "base_url": "http://192.168.100.xxx"
  "on_path": "/cm?cmnd=Power%20On"      (defaults shown are for Tasmota)
  "off_path": "/cm?cmnd=Power%20Off"
  "status_path": "/cm?cmnd=Power"
  "on_indicator": "ON"   (substring in the status response that means "on")
  "mac": "AA:BB:CC:DD:EE:FF"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import requests

from .base import Device


class HttpDevice(Device):
    def __init__(
        self,
        device_id,
        name,
        base_url,
        on_path="/cm?cmnd=Power%20On",
        off_path="/cm?cmnd=Power%20Off",
        status_path="/cm?cmnd=Power",
        on_indicator="ON",
        timeout=3,
        **config,
    ):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.on_path = on_path
        self.off_path = off_path
        self.status_path = status_path
        self.on_indicator = on_indicator
        self.timeout = timeout

    def turn_on(self):
        def do_request():
            requests.get(self.base_url + self.on_path, timeout=self.timeout)
        self.request_with_reresolve(do_request, requests.RequestException)

    def turn_off(self):
        def do_request():
            requests.get(self.base_url + self.off_path, timeout=self.timeout)
        self.request_with_reresolve(do_request, requests.RequestException)

    def is_on(self):
        def do_request():
            resp = requests.get(self.base_url + self.status_path, timeout=self.timeout)
            return self.on_indicator in resp.text
        try:
            return self.request_with_reresolve(do_request, requests.RequestException)
        except requests.RequestException:
            return False
