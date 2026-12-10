"""Water heater controller (NodeMCU/ESP8266) driver.

Hysteresis thermostat driving an SSR from a DS18B20 sensor, with slow PWM
support. Talks to the device's JSON REST API.

Config fields (in config.json):
  "base_url": "http://192.168.100.55"
  "mac": "CC:50:E3:0F:08:23"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import time

import requests

from .base import Device, _log_device_call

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

    # /api/schedule changes only when the user edits it, so it is cached
    # (10 min) — status() is polled every few seconds.
    _SCHEDULE_TTL = 600

    def schedule(self):
        """Efficiency schedule: [{i, active, hour, minute, setpoint, enabled},
        ...]. Each slot takes effect at hour:minute and holds until the next
        enabled slot (wrapping at midnight). Empty list on failure — the
        card hides the schedule UI rather than showing stale slots."""
        now = time.time()
        cached = getattr(self, "_sched_cache", None)
        if cached is not None and now - cached[0] < self._SCHEDULE_TTL:
            return cached[1]
        def do_request():
            resp = requests.get(self.base_url + "/api/schedule", timeout=3)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else []
        try:
            data = self.request_with_reresolve(
                do_request, (requests.RequestException, ValueError))
        except (requests.RequestException, ValueError):
            data = []
        self._sched_cache = (now, data)
        return data

    @_log_device_call("set_schedule")
    def set_schedule(self, slots):
        """Write up to 6 slots to the controller, one slot per call:
        /api/schedule/set?i=<idx>&active=0|1&hour=H&minute=M&setpoint=S&enabled=0|1
        (NOTE: POST /api/schedule is a no-op read on this firmware — the UI's
        setSlot() is the write path). `slots` is a list of
        {hour, minute, setpoint, enabled}; missing entries become disabled
        slots. Values are validated; after all six writes the result is
        verified with a fresh GET /api/schedule (10-min cache invalidated).
        Returns the verified stored list."""
        out = []
        for i in range(6):
            s = slots[i] if i < len(slots) else {}
            hour = int(s.get("hour", 0))
            minute = int(s.get("minute", 0))
            setpoint = float(s.get("setpoint", 0))
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError(f"slot {i}: hour/minute out of range")
            if not (0 <= setpoint <= 75):
                raise ValueError(f"slot {i}: setpoint out of range (0-75)")
            out.append({
                "i": i,
                "active": bool(s.get("enabled", False)),
                "hour": hour,
                "minute": minute,
                "setpoint": setpoint,
                "enabled": bool(s.get("enabled", False)),
            })

        for s in out:
            def do_set():
                resp = requests.get(
                    self.base_url + "/api/schedule/set",
                    params={
                        "i": s["i"],
                        "active": int(s["active"]),
                        "hour": s["hour"],
                        "minute": s["minute"],
                        "setpoint": s["setpoint"],
                        "enabled": int(s["enabled"]),
                    },
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                return resp.json()
            self.request_with_reresolve(
                do_set, (requests.RequestException, ValueError))

        self._sched_cache = None
        return self.schedule()

    @_log_device_call("set")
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
            "schedule": self.schedule(),
        })
        return base

    def get_history(self):
        """Chart series for a card: merged temp/setpoint points plus explicit
        heater-on run intervals, over the last 24h.

        With change-only storage each metric changes at its own cadence, so
        rows no longer share timestamps — the points are merged per-timestamp
        (temp/sp may be null) and the on-state is emitted separately as
        [start, end] run intervals (onRuns), which the card renders as
        bands. A per-point on flag would be meaningless for sparse rows
        (it only exists on the transition timestamps)."""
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
        # On-runs from the heaterOn series alone: state holds from one
        # transition until the next; a run still open at the latest sample
        # (heater on right now) closes at "now".
        on_runs = []
        start = None
        for t in sorted(ons):
            if ons[t]:
                if start is None:
                    start = t
            elif start is not None:
                on_runs.append([start, t])
                start = None
        if start is not None:
            on_runs.append([start, int(time.time())])
        actual = [[s, e, 0] for s, e in on_runs]
        # The controller's heaterOn flag can miss a run (the element runs,
        # the energy counter ticks, but the boolean never flips -- seen on
        # the 2026-12-01 04:00 slot). Infer such runs from the tempC
        # series: a rise >= 1.5 C over any 5-min lookback while not well
        # above setpoint, sustained >= 5 min. Emitted with inferred=1 so
        # the card renders them hatched.
        inferred = self._infer_heater_runs(temps, sps, actual)
        return {
            "history": out,
            "onRuns": sorted(actual + inferred, key=lambda r: r[0]),
            "days": 1,
        }

    # Temp-rise signature of real heating. The element's heat-up can be
    # slow (PWM-modulated: ~1.2 C/10 min observed on the 2026-12-01
    # 04:00 slot), so a per-point window only flags "rising" (10-min
    # rise >= 1.2 C); natural drift and post-eco cooling never do. The
    # real discriminator is the SUSTAINED total: a heat-up keeps climbing
    # 3-12 C, while hysteresis oscillation around a setpoint only rises
    # ~2 C per cycle (the intervening cool-down breaks continuity).
    _INFER_WINDOW = 600   # s of per-point lookback
    _INFER_RISE = 1.2     # C rise over the lookback window => "rising"
    _INFER_TOTAL = 3.0    # C total rise over a merged candidate run
    _INFER_MIN_RUN = 300  # s; shorter candidate runs are treated as noise

    def _infer_heater_runs(self, temps, sps, actual_runs):
        """Heating intervals implied by temperature rise that are not
        already covered by recorded heaterOn runs."""
        import bisect
        pts = sorted(temps.items())
        if len(pts) < 4:
            return []
        ts = [t for t, _ in pts]
        vals = [v for _, v in pts]
        sp_ts = sorted(sps)

        def sp_at(t):
            i = bisect.bisect_right(sp_ts, t) - 1
            return sps[sp_ts[i]] if i >= 0 else None

        def v_at(t):
            i = bisect.bisect_left(ts, t)
            if i <= 0:
                return vals[0]
            if i >= len(vals):
                return vals[-1]
            return vals[i - 1] if t - ts[i - 1] <= ts[i] - t else vals[i]

        rising = []
        for i, t in enumerate(ts):
            j = bisect.bisect_left(ts, t - self._INFER_WINDOW)
            if j == 0:
                continue
            if t - ts[j] < 120:
                continue
            if vals[i] - vals[j] < self._INFER_RISE:
                continue
            sp = sp_at(t)
            if sp is not None and vals[i] >= sp + 2:
                continue  # already well above setpoint: not a heat-up
            rising.append(t)

        runs = []
        for t in rising:
            if runs and t - runs[-1][1] <= self._INFER_WINDOW:
                runs[-1][1] = t
            else:
                runs.append([t - self._INFER_WINDOW, t])
        kept = []
        for s, e in runs:
            if e - s < self._INFER_MIN_RUN:
                continue
            if v_at(e) - v_at(s) < self._INFER_TOTAL:
                continue  # short oscillation / drift, not a heat-up
            if any(not (e <= a or s >= b) for a, b, _ in actual_runs):
                continue  # covered by a recorded run
            kept.append([s, e, 1])
        return kept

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
