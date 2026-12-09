"""Water heater advanced: learned weekly usage + generated weekly schedule.

The ESP controller only supports a fixed 6-slot DAILY schedule (no
weekday awareness), so this module is the "advanced" layer: it learns the
hot-water usage pattern from home.db history (a 7x24 grid per occurrence,
i.e. averaged over all occurrences of each weekday) and generates a
per-weekday proposed schedule that fits the 6-slot controller format, so
the user can apply one day's slots at a time.

Three learning bases (the card can switch between them):

basis="temp" (default) — WATER DRAWS.
  A draw session is detected on the tank tempC series: a drop of at least
  DROP_MIN_C within 30 min of a local peak. The session is followed until
  the tank is back within RECOVER_TOL_C of the active setpoint (the
  effSetpoint/setpoint change-only series define the active target), or
  6 h max. Each session yields:
    dT     — peak-to-trough temperature fall, proportional to the volume
             of hot water drawn
    recS   — time from trough back to the target (the "time required to
             reach the target temp"); None when the tank never fell below
             the target (e.g. during the 12:00 "off" slot at 20 C)
  The grid is ΔT per occurrence; the learned reheat rate (dT/recS across
  all sessions) sizes the preheat offset: the boost slot starts
  (boost setpoint − eco) / rate * PREHEAT_SAFETY minutes before the draw
  window. This measures actual usage, not element time, so schedule-driven
  preheats no longer pollute the pattern.

basis="element" — ELEMENT ON-TIME.
  heaterOn is change-only stored (a row per state flip). A run of
  on-time is [previous row ts, this row ts] when this row says off; an
  open run (last row is on) closes at "now". Each on-minute is bucketed
  by its local weekday and hour. A tank refire is a proxy for a draw, so
  on-minutes read as demand; schedule-driven preheats show up too, which
  is fine — the generated schedule simply keeps preheating where it
  already works.

basis="nn" — LEARNED NEURAL NET.
  A small pure-Python MLP (ml/water_heater_nn.py, weights in
  ml/water_heater_nn.json) trained on the tank-temperature draw history:
  features are circular weekday + hour, and it outputs P(a draw in each
  15-min weekday/hour bucket). Inference is a pure function of
  (weekday, hour) — no DB access. The 7x24 grid is the learned draw
  probability per hour; windows are the hours above the weekday average,
  with a fixed 1 h preheat offset (the net carries no reheat rate).

Setpoint policy (documented in the card):
  baseline / return-to-eco: 45 C (keep-warm)
  boost before a usage window: 55 C, or 60 C for heavy windows
  (temp basis: peak hour >= HEAVY_PEAK_DTC C per occurrence;
   element basis: >= HEAVY_PEAK_MIN minutes per occurrence).
At most 2 windows per day (1 baseline + 2x boost + 2x eco-return = 5 of
the 6 available slots).
"""

import bisect
import datetime
import json
import os
import threading
import time

import store
from ml import water_heater_nn as wnn

WINDOW_DAYS = 84          # ~12 weeks of history to learn from
CACHE_TTL_S = 30 * 60     # grid barely changes inside 30 min
ECO_SP = 45.0
BOOST_SP = 55.0
HEAVY_BOOST_SP = 60.0
MAX_WINDOWS = 2
PREHEAT_MIN = 60          # element basis: boost starts 1 h before window
RETURN_MIN = 60           # back to eco 1 h after the window ends
HEAVY_PEAK_MIN = 15.0     # element basis: peak hour this big (min/occ) -> 60 C

# temp basis
DROP_WINDOW_S = 30 * 60   # a draw must start within 30 min of the local peak
DROP_MIN_C = 2.5          # drop size that counts as a draw session
SESSION_MAX_S = 6 * 3600  # follow a session for at most 6 h
RECOVER_TOL_C = 1.0       # recovered = within 1 C of the active setpoint
MIN_SESSION_DTC = 2.0     # discard sessions that moved less than this
HEAVY_PEAK_DTC = 8.0      # temp basis: peak hour this big (C/occ) -> 60 C
PREHEAT_SAFETY = 1.5      # reheat rate is optimistic; add 50% headroom
PREHEAT_MIN_CLAMP = 30    # ...but never closer than 30 min
PREHEAT_MAX_CLAMP = 240   # ...nor farther than 4 h (a full preheat day)
THR_FLOOR_DTC = 2.0       # window threshold floor, C per occurrence

_lock = threading.Lock()
_cache = {}  # (device_id, basis) -> (built_at, payload)


def invalidate_cache():
    """Drop cached profiles (called after the NN is retrained so the new
    weights show up on the next ?basis=nn request)."""
    with _lock:
        _cache.clear()

_DOW_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday",
              "Friday", "Saturday", "Sunday"]


def _local_dt(ts):
    return datetime.datetime.fromtimestamp(ts)


def _median(xs):
    if not xs:
        return 0.0
    s = sorted(xs)
    return s[len(s) // 2]


# ----------------------------------------------------------------------
# element basis (heaterOn on-minutes)
# ----------------------------------------------------------------------

def _on_runs(series, now_ts):
    """Change-only heaterOn series [{t, v}] -> [(start, end)] on-runs."""
    runs = []
    prev_t, prev_v = None, 0
    for p in series:
        if prev_v == 1:
            runs.append((prev_t, p["t"]))
        prev_t, prev_v = p["t"], p["v"]
    # The most recent row IS the current state: an open on-run closes at now.
    if prev_v == 1:
        runs.append((prev_t, now_ts))
    # Trim to runs fully/partially inside the window.
    since = now_ts - WINDOW_DAYS * 86400
    out = []
    for s, e in runs:
        s2 = max(s, since)
        if e > s2:
            out.append((s2, min(e, now_ts)))
    return out


def _build_grid(runs):
    """On-runs -> (grid 7x24 on-minutes per occurrence, dow_seen days)."""
    total = [[0.0] * 24 for _ in range(7)]
    days = [set() for _ in range(7)]
    for s, e in runs:
        cur = datetime.datetime.fromtimestamp(s)
        end = datetime.datetime.fromtimestamp(e)
        while cur < end:
            if cur.hour < 23:
                nxt = datetime.datetime(cur.year, cur.month, cur.day,
                                        cur.hour + 1)
            else:
                nxt = (cur + datetime.timedelta(days=1)).replace(
                    hour=0, minute=0, second=0)
            seg = min(end, nxt)
            total[cur.weekday()][cur.hour] += (seg - cur).total_seconds() / 60.0
            days[cur.weekday()].add(cur.date())
            cur = seg
    seen = [len(d) for d in days]
    grid = []
    for dow in range(7):
        n = seen[dow]
        grid.append([round(v / n, 2) for v in total[dow]] if n else [0.0] * 24)
    return grid, seen


# ----------------------------------------------------------------------
# temp basis (draw sessions from tempC drops)
# ----------------------------------------------------------------------

def _setpoint_line(eff, sp):
    """Merged effSetpoint/setpoint change-only series -> t -> active target."""
    pts = sorted((p["t"], p["v"]) for p in list(eff) + list(sp))
    ts = [p[0] for p in pts]
    vals = [p[1] for p in pts]

    def fn(t):
        i = bisect.bisect_right(ts, t) - 1
        return vals[i] if i >= 0 else 49.0
    return fn


def _draw_sessions(temp, target_fn, now_ts):
    """tempC [{t, v}] -> draw sessions [{start, dT, recS, dow, hour}].

    A session starts at a local peak and counts as a draw when the tank
    falls DROP_MIN_C within DROP_WINDOW_S. It is followed to the trough
    and then until the tank is back within RECOVER_TOL_C of the active
    setpoint (only if it actually fell below it)."""
    ts = [p["t"] for p in temp]
    v = [p["v"] for p in temp]
    n = len(ts)
    since = now_ts - WINDOW_DAYS * 86400
    sessions = []
    i = 0
    while i < n - 2:
        if ts[i] < since:
            i += 1
            continue
        j = min(bisect.bisect_left(ts, ts[i] + DROP_WINDOW_S), n)
        peak_i = max(range(i, j), key=lambda x: v[x])
        k = peak_i
        drop_end = None
        while k < n and ts[k] - ts[peak_i] <= DROP_WINDOW_S:
            if v[peak_i] - v[k] >= DROP_MIN_C:
                drop_end = k
                break
            k += 1
        if drop_end is None:
            i = max(i + 1, j)
            continue
        # Follow the session to the trough, then to recovery.
        min_i = peak_i
        rec_i = None
        below = False
        x = peak_i
        while x + 1 < n and ts[x] - ts[peak_i] <= SESSION_MAX_S:
            x += 1
            if v[x] < v[min_i]:
                min_i = x
            tgt = target_fn(ts[x])
            if v[x] < tgt - RECOVER_TOL_C:
                below = True
            elif below and v[x] >= tgt - RECOVER_TOL_C:
                rec_i = x
                break
        dT = v[peak_i] - v[min_i]
        if dT >= MIN_SESSION_DTC:
            t = ts[peak_i]
            sessions.append({
                "start": t,
                "dT": round(dT, 1),
                "recS": int(ts[rec_i] - ts[min_i]) if rec_i is not None else None,
                "dow": _local_dt(t).weekday(),
                "hour": _local_dt(t).hour,
            })
        # A new session can only start after this one recovered (or
        # after its trough if it never did) — this dedupes the stepped
        # fall of one long shower into a single session.
        i = (rec_i if rec_i is not None else min_i) + 1
    return sessions


def _temp_grid(sessions, seen):
    """Sessions -> 7x24 ΔT-per-occurrence grid."""
    total = [[0.0] * 24 for _ in range(7)]
    for s in sessions:
        total[s["dow"]][s["hour"]] += s["dT"]
    grid = []
    for dow in range(7):
        n = seen[dow]
        grid.append([round(total[dow][h] / n, 2) for h in range(24)]
                    if n else [0.0] * 24)
    return grid


def _temp_seen(temp, now_ts):
    """Calendar coverage: distinct local dates with tempC per weekday."""
    since = now_ts - WINDOW_DAYS * 86400
    days = [set() for _ in range(7)]
    for p in temp:
        if p["t"] >= since:
            dt = _local_dt(p["t"])
            days[dt.weekday()].add(dt.date())
    return [len(s) for s in days]


def _reheat_rate(sessions):
    """Mean reheat rate C/min across sessions that actually reheated."""
    rates = []
    for s in sessions:
        if s["recS"] and s["dT"] >= MIN_SESSION_DTC:
            rates.append(s["dT"] / (s["recS"] / 60.0))
    return (sum(rates) / len(rates)) if rates else 0.0


# ----------------------------------------------------------------------
# window detection + slot generation (shared)
# ----------------------------------------------------------------------

def _windows(values, seen, thr_floor):
    """Hourly per-occurrence values -> [(start_h, end_h, total, peak_h), ...]
    best-first. A peak hour is >= max(thr_floor, 1.5x the all-hour average);
    adjacent (and 1-hour-bridged) peak hours merge into a window."""
    if seen < 4:  # not enough weeks of this weekday to trust the pattern
        return []
    nz = [v for v in values if v > 0]
    if not nz:
        return []
    mx = max(values)
    if mx <= 0:
        return []
    # Denominator: mean over ALL 24 h (zeros included) — a single-hour
    # spike must still clear the threshold; a pure mean-nz of the spikes
    # alone would scale with the spike and swallow it.
    mean_all = sum(values) / 24.0
    thr = max(thr_floor, 1.5 * mean_all)
    is_peak = [v >= thr and v >= 0.25 * mx for v in values]
    # Bridge single-hour dips at half threshold between peaks.
    bridged = list(is_peak)
    i = 0
    while i < 24:
        if is_peak[i]:
            i += 1
            continue
        if (0 < i < 23 and is_peak[i - 1] and is_peak[i + 1]
                and values[i] >= thr / 2):
            bridged[i] = True
        i += 1
    windows = []
    i = 0
    while i < 24:
        if not bridged[i]:
            i += 1
            continue
        j = i
        while j + 1 < 24 and bridged[j + 1]:
            j += 1
        total = sum(values[i:j + 1])
        peak_h = max(range(i, j + 1), key=lambda h: values[h])
        windows.append((i, j, total, peak_h))
        i = j + 1
    windows.sort(key=lambda w: -w[2])
    return windows[:MAX_WINDOWS]


def _preheat_offset_min(boost, rec_rate_cpm):
    """Minutes before the window the boost must start.

    temp basis: from the learned reheat rate with safety headroom.
    element basis (no rate): fixed PREHEAT_MIN."""
    if not rec_rate_cpm:
        return float(PREHEAT_MIN)
    mins = PREHEAT_SAFETY * (boost - ECO_SP) / rec_rate_cpm
    return float(min(max(mins, PREHEAT_MIN_CLAMP), PREHEAT_MAX_CLAMP))


def _slots_for_day(values, seen, heavy_peak, rec_rate_cpm, thr_floor):
    """Generated <=6 slots [{hour, minute, setpoint, kind}] for one weekday."""
    slots = [{"hour": 0, "minute": 0, "setpoint": ECO_SP, "kind": "baseline"}]
    for (s_h, e_h, total, peak_h) in _windows(values, seen, thr_floor):
        boost = HEAVY_BOOST_SP if values[peak_h] >= heavy_peak else BOOST_SP
        off = _preheat_offset_min(boost, rec_rate_cpm)
        b_min = int(round((s_h * 60 - off) % 1440))
        r_min = int(round(((e_h + 1) * 60 + RETURN_MIN) % 1440))
        slots.append({"hour": b_min // 60, "minute": b_min % 60,
                      "setpoint": boost, "kind": "boost"})
        slots.append({"hour": r_min // 60, "minute": r_min % 60,
                      "setpoint": ECO_SP, "kind": "return"})
    # Dedupe same-time slots (a midnight wrap can collide with the
    # baseline): keep the higher setpoint.
    by_time = {}
    for s in slots:
        key = (s["hour"], s["minute"])
        if key not in by_time or s["setpoint"] > by_time[key]["setpoint"]:
            by_time[key] = dict(s)
    return [by_time[k] for k in sorted(by_time)]


# ----------------------------------------------------------------------
# entry point
# ----------------------------------------------------------------------

def weekly_profile(device_id, current_slots=None, basis="temp"):
    """Learned 7x24 grid + generated weekly schedule (30-min cache).

    basis: "temp" (draw sessions from tempC drops, default) or "element"
    (heaterOn on-minutes).
    current_slots: enabled slots from the controller (device status),
    echoed back so the card can compare day by day."""
    if basis not in ("temp", "element", "nn"):
        basis = "temp"
    key = (device_id, basis)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_TTL_S:
            return hit[1]

    now_ts = int(time.time())

    if basis == "element":
        series = store.get_series(device_id, "heaterOn",
                                  since_seconds=WINDOW_DAYS * 86400)
        grid, seen = _build_grid(_on_runs(series, now_ts))
        sessions = None
        rate = 0.0
        heavy = HEAVY_PEAK_MIN
        thr = 3.0
        grid_kind = "onMin"
    elif basis == "nn":
        # Learned NN (pure function of weekday/hour; no DB access).
        model, _meta = wnn.nn_model()
        grid = wnn.nn_grid(model)
        seen = [13] * 7          # global model trained on ~12+ weeks
        sessions = None
        rate = 0.0               # fixed HEAT_LEAD preheat offset
        heavy = wnn.PEAK_HEAVY   # peak prob -> 60 C
        thr = wnn.PEAK_BOOST     # peak prob floor -> a window at all
        grid_kind = "drawProb"
    else:
        temp = store.get_series(device_id, "tempC",
                                since_seconds=WINDOW_DAYS * 86400)
        target_fn = _setpoint_line(
            store.get_series(device_id, "effSetpoint",
                             since_seconds=WINDOW_DAYS * 86400),
            store.get_series(device_id, "setpoint",
                             since_seconds=WINDOW_DAYS * 86400))
        sessions = _draw_sessions(temp, target_fn, now_ts)
        seen = _temp_seen(temp, now_ts)
        grid = _temp_grid(sessions, seen)
        rate = _reheat_rate(sessions)
        heavy = HEAVY_PEAK_DTC
        thr = THR_FLOOR_DTC
        grid_kind = "dTC"

    total_min = [round(sum(row), 1) for row in grid]

    weekly = []
    for dow in range(7):
        slots = _slots_for_day(grid[dow], seen[dow], heavy, rate, thr)
        entry = {
            "dow": dow,
            "name": _DOW_NAMES[dow],
            "seenDays": seen[dow],
            "totalMin": total_min[dow],
            "slots": slots,
        }
        if sessions is not None:
            dow_sessions = [s for s in sessions if s["dow"] == dow]
            recs = [s["recS"] for s in dow_sessions if s["recS"]]
            entry["draws"] = len(dow_sessions)
            entry["avgRecMin"] = round(sum(recs) / len(recs) / 60.0) if recs else None
        weekly.append(entry)

    policy = {
        "eco": ECO_SP,
        "boost": BOOST_SP,
        "heavyBoost": HEAVY_BOOST_SP,
        "returnMin": RETURN_MIN,
        "maxWindows": MAX_WINDOWS,
    }
    if basis == "nn":
        policy["preheatMin"] = PREHEAT_MIN
        method = ("Pure-Python NN trained on tank-temperature draw history: "
                  "P(a draw in each 15-min weekday/hour bucket). The 7x24 "
                  "grid is the learned draw probability. Windows: hours "
                  "above the weekday average; 00:00 eco baseline, boost 1 h "
                  "before each top window, eco return 1 h after. The ESP "
                  "holds one pooled daily schedule (see nn basis).")
    elif sessions is None:
        policy["preheatMin"] = PREHEAT_MIN
        method = ("On-minutes per occurrence of each weekday, learned from "
                  f"{WINDOW_DAYS} days of heaterOn history. Windows: hours "
                  "above max(3 min, 1.5x weekday average). Slots: 00:00 "
                  "eco baseline, boost 1 h before each of the top-2 "
                  "windows, eco return 1 h after each window.")
    else:
        policy["preheatSafety"] = PREHEAT_SAFETY
        policy["dropMinC"] = DROP_MIN_C
        recs = [s["recS"] for s in sessions if s["recS"]]
        method = ("Draw sessions learned from tank temperature drops of "
                  f">= {DROP_MIN_C} C within 30 min, over {WINDOW_DAYS} days. "
                  f"{len(sessions)} sessions; median draw "
                  f"{_median([s['dT'] for s in sessions]):.1f} C "
                  "(proportional to volume). Boost offset from the learned "
                  f"reheat rate ({rate * 10:.1f} C/10 min x "
                  f"{PREHEAT_SAFETY} safety); slots: 00:00 eco baseline, "
                  "boost before each of the top-2 draw windows, eco return "
                  f"{RETURN_MIN} min after each window.")

    payload = {
        "deviceId": device_id,
        "basis": basis,
        "gridKind": grid_kind,
        "builtAt": now_ts,
        "windowDays": WINDOW_DAYS,
        "policy": policy,
        "grid": grid,
        "dowSeen": seen,
        "currentSlots": current_slots or [],
        "weekly": weekly,
        "method": method,
    }
    if sessions is not None:
        payload["sessions"] = len(sessions)
        payload["sessionsPerDay"] = round(len(sessions) / max(WINDOW_DAYS, 1), 2)
        payload["reheatRateCPM"] = round(rate, 3)
        payload["avgRecoveryMin"] = round(sum(recs) / len(recs) / 60.0) if recs else None
        payload["recoveredSessions"] = len(recs)
    if basis == "nn":
        payload["nnMeta"] = {k: _meta.get(k) for k in
                             ("trainedAt", "valBce", "corr96", "trainPos",
                              "nBuckets", "days")}
    with _lock:
        _cache[key] = (time.time(), payload)
    return payload


# ---------------------------------------------------------------------------
# Pushing a learned weekday to the controller. The ESP holds 6 fixed daily
# slots with no weekday awareness, so pushing = replacing all 6 slots with
# one weekday's generated slots + enabling schedule mode. The daily cron
# (automations/water_heater_weekly_push.py) and the manual dashboard push
# (POST /api/devices/<id>/waterheater/weekly/apply) share apply_weekday().

_APPLY_LOCK = threading.Lock()
_STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "water_heater_last_push.json")


def _save_last_push(info):
    try:
        with open(_STATE_FILE, "w") as f:
            json.dump(info, f)
    except OSError:
        pass


def load_last_push():
    """Last applied push (persisted across restarts) or None."""
    try:
        with open(_STATE_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def apply_weekday(device, device_id, dow, basis="temp", source="manual"):
    """Push `dow`'s (0=Monday) generated slots to the controller and enable
    schedule mode. Serialised via _APPLY_LOCK (cron vs manual). Returns the
    last-push info dict, also persisted to water_heater_last_push.json."""
    if not (0 <= int(dow) <= 6):
        raise ValueError("dow must be 0-6 (0=Monday)")
    if basis not in ("temp", "element", "nn"):
        raise ValueError("basis must be 'temp', 'element' or 'nn'")
    dow = int(dow)
    with _APPLY_LOCK:
        try:
            status = device.status()
        except Exception:
            status = {}
        cur = [s for s in (status.get("schedule") or []) if s.get("enabled")]
        prof = weekly_profile(device_id, cur, basis)
        day = prof["weekly"][dow]
        slots = [{**s, "enabled": True} for s in day["slots"]]
        if not slots:
            raise ValueError(f"no slots generated for {day['name']}")
        saved = device.set_schedule(slots)
        try:
            device.apply(use_schedule=True)
        except Exception as exc:
            print(f"[weekly-push] WARNING: slots stored but useSchedule set "
                  f"failed: {exc}", flush=True)
        try:
            use_sched = bool(device.status().get("useSchedule"))
        except Exception:
            use_sched = None
        info = {
            "ts": int(time.time()),
            "dow": dow,
            "day": day["name"],
            "slots": [[s["hour"], s["minute"], int(s["setpoint"])] for s in slots],
            "basis": basis,
            "source": source,
            "useSchedule": use_sched,
            "stored": saved,
        }
        _save_last_push(info)
        print(f"[weekly-push] {source}: pushed {day['name']} ({len(slots)} slots) "
              f"to {device_id}, useSchedule={use_sched}", flush=True)
        return info
