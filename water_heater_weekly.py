"""Water heater advanced: learned weekly usage + generated weekly schedule.

The ESP controller only supports a fixed 6-slot DAILY schedule (no
weekday awareness), so this module is the "advanced" layer: it learns the
hot-water usage pattern from the heaterOn transition history in home.db
(a 7x24 grid of on-minutes per occurrence, i.e. averaged over all
occurrences of each weekday) and generates a per-weekday proposed schedule
that fits the 6-slot controller format, so the user can apply one day's
slots at a time.

Data basis: heaterOn is change-only stored (a row per state flip). A run
of on-time is [previous row ts, this row ts] when this row says off; an
open run (last row is on) closes at "now". Each on-minute is bucketed by
its local weekday and hour. A tank refire is a proxy for a hot-water draw,
so on-minutes read as demand; schedule-driven preheats show up too, which
is fine — the generated schedule simply keeps preheating where it
already works.

Setpoint policy (documented in the card):
  baseline / return-to-eco: 45 C (keep-warm)
  boost before a usage window: 55 C, or 60 C for heavy windows
  (peak hour >= HEAVY_PEAK_MIN minutes of on-time per occurrence).
At most 2 windows per day (1 baseline + 2x boost + 2x eco-return = 5 of
the 6 available slots).
"""

import datetime
import threading
import time

import store

WINDOW_DAYS = 84          # ~12 weeks of history to learn from
CACHE_TTL_S = 30 * 60     # grid barely changes inside 30 min
ECO_SP = 45.0
BOOST_SP = 55.0
HEAVY_BOOST_SP = 60.0
HEAVY_PEAK_MIN = 15.0     # peak hour this big (min/occurrence) -> 60 C boost
MAX_WINDOWS = 2
PREHEAT_MIN = 60          # boost starts 1 h before the window begins
RETURN_MIN = 60           # back to eco 1 h after the window ends

_lock = threading.Lock()
_cache = {}  # device_id -> (built_at, payload)

_DOW_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday",
              "Friday", "Saturday", "Sunday"]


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


def _windows(values, seen):
    """Hourly on-minutes/occurrence -> [(start_h, end_h, total, peak_h), ...]
    best-first. A peak hour is >= max(3 min, 1.5x the non-zero average);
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
    thr = max(3.0, 1.5 * mean_all)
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


def _slots_for_day(values, seen):
    """Generated <=6 slots [{hour, minute, setpoint, kind}] for one weekday."""
    slots = [{"hour": 0, "minute": 0, "setpoint": ECO_SP, "kind": "baseline"}]
    for (s_h, e_h, total, peak_h) in _windows(values, seen):
        boost = HEAVY_BOOST_SP if values[peak_h] >= HEAVY_PEAK_MIN else BOOST_SP
        b_min = (s_h * 60 - PREHEAT_MIN) % 1440
        r_min = ((e_h + 1) * 60 + RETURN_MIN) % 1440
        slots.append({"hour": b_min // 60, "minute": b_min % 60,
                      "setpoint": boost, "kind": "boost"})
        slots.append({"hour": r_min // 60, "minute": r_min % 60,
                      "setpoint": ECO_SP, "kind": "return"})
    # Dedupe same-time slots (a midnight wrap can collide with the
    # baseline): keep the higher setpoint, merge kind tags.
    by_time = {}
    for s in slots:
        key = (s["hour"], s["minute"])
        if key not in by_time or s["setpoint"] > by_time[key]["setpoint"]:
            by_time[key] = dict(s)
    out = [by_time[k] for k in sorted(by_time)]
    # kind is informational for the card; drop it from the controller-
    # shape so the slots could be applied verbatim.
    return out


def weekly_profile(device_id, current_slots=None):
    """Learned 7x24 grid + generated weekly schedule (30-min cache).

    current_slots: enabled slots from the controller (device status),
    echoed back so the card can compare day by day."""
    with _lock:
        hit = _cache.get(device_id)
        if hit and time.time() - hit[0] < CACHE_TTL_S:
            return hit[1]

    now_ts = int(time.time())
    series = store.get_series(device_id, "heaterOn",
                              since_seconds=WINDOW_DAYS * 86400)
    grid, seen = _build_grid(_on_runs(series, now_ts))
    weekly = []
    for dow in range(7):
        slots = _slots_for_day(grid[dow], seen[dow])
        weekly.append({
            "dow": dow,
            "name": _DOW_NAMES[dow],
            "seenDays": seen[dow],
            "totalMin": round(sum(grid[dow]), 1),
            "slots": slots,
        })
    payload = {
        "deviceId": device_id,
        "builtAt": now_ts,
        "windowDays": WINDOW_DAYS,
        "policy": {
            "eco": ECO_SP,
            "boost": BOOST_SP,
            "heavyBoost": HEAVY_BOOST_SP,
            "preheatMin": PREHEAT_MIN,
            "returnMin": RETURN_MIN,
            "maxWindows": MAX_WINDOWS,
        },
        "grid": grid,
        "dowSeen": seen,
        "currentSlots": current_slots or [],
        "weekly": weekly,
        "method": ("On-minutes per occurrence of each weekday, learned from "
                   f"{WINDOW_DAYS} days of heaterOn history. Windows: hours "
                   "above max(3 min, 1.5x weekday average). Slots: 00:00 "
                   "eco baseline, boost 1 h before each of the top-2 "
                   "windows, eco return 1 h after each window."),
    }
    with _lock:
        _cache[device_id] = (time.time(), payload)
    return payload
