"""Daikin Emura-style AC unit driver, using the unofficial local HTTP API
documented at https://github.com/ael-code/daikin-control

Quirks of this API (not a typical REST/JSON API):
  - Both "get" and "set" endpoints are plain GET requests.
  - Responses are NOT JSON: they're comma-separated key=value pairs, e.g.
    "ret=OK,pow=1,mode=3,stemp=26.0,shum=0,f_rate=A,f_dir=3,..."
  - /aircon/set_control_info requires a full set of "mandatory" params
    every time (pow, mode, stemp, shum, f_rate, f_dir), even if you only
    want to change one of them. This driver always reads current state
    first and merges in the requested changes before writing.

Config fields (in config.json):
  "base_url": "http://192.168.100.11"
  "mac": "80:C5:F2:0F:8A:68"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import requests

from .base import Device, _log_device_call

# AC operating mode <-> Daikin numeric mode code.
# 0, 1 and 7 are all reported as "auto" by the unit; we always *write* 0.
MODE_TO_CODE = {
    "auto": "0",
    "dry": "2",
    "cold": "3",
    "hot": "4",
    "fan": "6",
}
CODE_TO_MODE = {
    "0": "auto",
    "1": "auto",
    "7": "auto",
    "2": "dry",
    "3": "cold",
    "4": "hot",
    "6": "fan",
}

# Fan rate: "A" = auto, "B" = quiet, "3".."7" = speed levels 1-5.
VALID_FAN_RATES = {"A", "B", "3", "4", "5", "6", "7"}

# Fan direction: 0 = stopped, 1 = vertical swing, 2 = horizontal swing, 3 = both.
VALID_FAN_DIRS = {"0", "1", "2", "3"}


def _parse_kv(text):
    """Parses Daikin's "k1=v1,k2=v2,..." response format into a dict."""
    result = {}
    for pair in text.strip().split(","):
        if "=" in pair:
            key, _, value = pair.partition("=")
            result[key] = value
    return result


class DaikinDevice(Device):
    card_type = "aircon"
    is_aircon = True  # lets app.py gate the /aircon control route

    def __init__(self, device_id, name, base_url, timeout=5, **config):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.timeout = timeout
        self._static_info = None  # cached basic_info + model_info, fetched once
        # Persistent session: extended_status() makes 4+ sequential GETs
        # per poll (control/sensor/week/price info); reusing one connection
        # instead of a fresh handshake each time noticeably cuts latency.
        self._session = requests.Session()

    def _get(self, path, params=None):
        def do_request():
            resp = self._session.get(self.base_url + path, params=params, timeout=self.timeout)
            resp.raise_for_status()
            return _parse_kv(resp.text)
        return self.request_with_reresolve(do_request, requests.RequestException)

    def _control_info(self):
        return self._get("/aircon/get_control_info")

    def _sensor_info(self):
        return self._get("/aircon/get_sensor_info")

    def _week_power(self):
        return self._get("/aircon/get_week_power")

    def _price(self):
        return self._get("/aircon/get_price")

    def _get_static_info(self):
        """Firmware/model/network info that never changes at runtime.
        Fetched once and cached, refreshed only if a previous fetch failed.
        """
        if self._static_info is not None:
            return self._static_info
        try:
            basic = self._get("/common/basic_info")
            model = self._get("/aircon/get_model_info")
        except requests.RequestException:
            return {}

        self._static_info = {
            "firmwareVersion": basic.get("ver"),
            "model": model.get("model"),
            "macAddress": basic.get("mac"),
            "wifiSsid": basic.get("ssid"),
        }
        return self._static_info

    @_log_device_call("apply")
    def apply(self, pow=None, mode=None, temp=None, fan_rate=None, fan_dir=None):
        """Merges the requested changes on top of current state and writes
        them back. Any argument left as None keeps its current value.
        """
        current = self._control_info()

        params = {
            "pow": current.get("pow", "0"),
            "mode": current.get("mode", "0"),
            "stemp": current.get("stemp", "25"),
            "shum": current.get("shum", "0"),
            "f_rate": current.get("f_rate", "A"),
            "f_dir": current.get("f_dir", "0"),
        }

        # stemp/shum can come back non-numeric in some modes — "M" in
        # dry mode, "--" in fan mode. Writing them back verbatim makes the
        # unit reject the ENTIRE write with ret=PARAM NG (silently breaking
        # every change out of those modes), so replace any non-numeric
        # value with a sane default.
        try:
            float(params["stemp"])
        except (TypeError, ValueError):
            params["stemp"] = "25"
        try:
            float(params["shum"])
        except (TypeError, ValueError):
            params["shum"] = "0"

        if pow is not None:
            params["pow"] = "1" if pow else "0"
        if mode is not None:
            params["mode"] = MODE_TO_CODE.get(mode, params["mode"])
        if temp is not None:
            params["stemp"] = str(temp)
        if fan_rate is not None and fan_rate in VALID_FAN_RATES:
            params["f_rate"] = fan_rate
        if fan_dir is not None and str(fan_dir) in VALID_FAN_DIRS:
            params["f_dir"] = str(fan_dir)

        result = self._get("/aircon/set_control_info", params=params)
        # The unit answers ret=OK on success and ret=PARAM NG / ret=ERR when
        # it rejects the write (e.g. a bad parameter). Surface that as an
        # error instead of silently pretending the change landed.
        if result.get("ret") != "OK":
            raise RuntimeError(f"AC {self.id} rejected set_control_info {params}: {result}")
        return result

    def turn_on(self):
        self.apply(pow=True)

    def turn_off(self):
        self.apply(pow=False)

    def is_on(self):
        try:
            return self._control_info().get("pow") == "1"
        except requests.RequestException:
            return False

    def extended_status(self):
        try:
            control = self._control_info()
            sensor = self._sensor_info()
        except requests.RequestException:
            return {}

        try:
            week = self._week_power()
        except requests.RequestException:
            week = {}

        try:
            price = self._price()
        except requests.RequestException:
            price = {}

        static_info = self._get_static_info()

        stemp = control.get("stemp")
        try:
            target_temp = float(stemp) if stemp not in (None, "M", "") else None
        except ValueError:
            target_temp = None

        def to_float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        def to_int(value):
            try:
                return int(value)
            except (TypeError, ValueError):
                return None

        today_runtime_min = to_int(week.get("today_runtime"))
        week_datas = week.get("datas")
        week_kwh_values = []
        if week_datas:
            try:
                daily_wh = [int(v) for v in week_datas.split("/")]
                week_kwh_values = [round(wh / 1000, 2) for wh in daily_wh]
            except ValueError:
                week_kwh_values = []

        # NOTE: unit is a best-effort community-sourced interpretation
        # (Wh/day), not officially documented by Daikin. Treat as estimate.
        today_kwh = week_kwh_values[-1] if week_kwh_values else None
        week_kwh = round(sum(week_kwh_values), 2) if week_kwh_values else None

        price_int = to_float(price.get("price_int"))
        price_dec = to_float(price.get("price_dec"))
        price_per_kwh = None
        if price_int is not None:
            price_per_kwh = round(price_int / 100 + (price_dec or 0) / 100 / 100, 4)

        estimated_cost_today = (
            round(today_kwh * price_per_kwh, 2) if today_kwh is not None and price_per_kwh is not None else None
        )

        return {
            "mode": CODE_TO_MODE.get(control.get("mode"), "auto"),
            "targetTemp": target_temp,
            "fanRate": control.get("f_rate"),
            "fanDir": control.get("f_dir"),
            "indoorTempC": to_float(sensor.get("htemp")),
            "outdoorTempC": to_float(sensor.get("otemp")),
            "humidityPct": to_float(sensor.get("hhum")),
            "compressorFreq": to_int(sensor.get("cmpfreq")),
            "errorCode": sensor.get("err"),
            "todayRuntimeMin": today_runtime_min,
            "todayEnergyKwhEstimate": today_kwh,
            "weekEnergyKwhEstimate": week_kwh,
            "dailyEnergyKwhEstimates": week_kwh_values,
            "pricePerKwhEstimate": price_per_kwh,
            "estimatedCostToday": estimated_cost_today,
            **static_info,
        }
