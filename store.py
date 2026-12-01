"""Central SQLite persistence for the home controller.

Stores two things:
  1. Time-series samples for every device (temp, power, humidity, etc.),
     recorded periodically by a background sampler.
  2. Arbitrary settings/state as JSON key/value pairs.

SQLite is a single file, zero external services, and comfortably handles
this scale on a Raspberry Pi 2. WAL mode keeps reads/writes from blocking
each other so the dashboard stays responsive while the sampler writes.
"""

import bisect
import calendar
import json
import os
import sqlite3
import threading
import time
from datetime import datetime

_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "home.db")

# Which numeric fields from each device's status() we sample. Keys are the
# status field names; anything not present on a given device is skipped.
SAMPLED_METRICS = [
    "tempC", "temperature", "temperatureC", "humidity", "humidityPct", "aqi",
    "totalPower", "targetTemp", "indoorTempC", "outdoorTempC",
    "battery", "setpoint", "effSetpoint", "motorSpeed", "filterLifeRemainingPct",
    "heaterOn", "pwmDutyPct", "compressorFreq", "totalEnergyKwh",
    # on-state of every device (0/1) + the multi-split AC system energy
    # (recorded once, from the primary_compressor_sensor unit; resets at
    # local midnight). Added 2026-11-30.
    "on", "todayEnergyKwhEstimate",
    # Denon AVR real power state (telnet:23) + master volume level 00-98
    "power", "avVolume",
]

# Retention: drop samples older than this many days. Kept long enough to
# compare the current calendar month against the previous one (worst case:
# checking on the last day of a 31-day month against a previous 31-day
# month is ~62 days back), plus a safety margin.
RETENTION_DAYS = 95

DAY_TARIFF_EUR_PER_KWH = 0.151392
NIGHT_TARIFF_EUR_PER_KWH = 0.090228


def _day_tariff_start_hour(month, day):
    return 6 if month in (1, 2, 3, 11, 12) else 7


def _is_day_tariff(ts):
    lt = time.localtime(ts)
    start_hour = _day_tariff_start_hour(lt.tm_mon, lt.tm_mday)
    return start_hour <= lt.tm_hour < (start_hour + 16)


def _cost_for_hour(ts, kwh):
    if kwh is None:
        return None
    rate = DAY_TARIFF_EUR_PER_KWH if _is_day_tariff(ts) else NIGHT_TARIFF_EUR_PER_KWH
    return round(kwh * rate, 6)


def _month_start_ts(now_ts):
    lt = time.localtime(now_ts)
    return int(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))


def _prev_month_start_ts(month_start_ts):
    """Epoch seconds for local midnight on the 1st of the month before the
    one starting at `month_start_ts`.
    """
    lt = time.localtime(month_start_ts - 1)  # a moment before month_start_ts is still the previous month
    return int(time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1)))


def _month_kwh_and_cost(timestamps, values, month_start_ts, day_count, now_cap=None):
    """Sums per-hour kWh/cost for `day_count` days starting at
    `month_start_ts`, using the (sorted) timestamps/values arrays already
    loaded by the caller. Stops early at `now_cap` (epoch seconds) if given,
    for a month that's still in progress.

    Returns (kwh_total, cost_total, has_any_data).
    """

    def value_at(ts):
        idx = bisect.bisect_right(timestamps, ts) - 1
        if idx < 0:
            return None
        return values[idx]

    kwh_total = 0.0
    cost_total = 0.0
    has_any = False
    for day_offset in range(day_count):
        day_ts = month_start_ts + day_offset * 86400
        for h in range(24):
            hour_start = day_ts + h * 3600
            if now_cap is not None and hour_start >= now_cap:
                return round(kwh_total, 3), round(cost_total, 2), has_any
            v0 = value_at(hour_start)
            v1 = value_at(hour_start + 3600)
            if v0 is not None and v1 is not None:
                kwh = round(v1 - v0, 3)
                kwh_total += kwh
                cost_total += _cost_for_hour(hour_start, kwh) or 0.0
                has_any = True
    return round(kwh_total, 3), round(cost_total, 2), has_any

_lock = threading.Lock()
_conn = None


def _connect():
    global _conn
    if _conn is None:
        _conn = sqlite3.connect(_DB_PATH, check_same_thread=False, timeout=10)
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
    return _conn


def init_db():
    with _lock:
        conn = _connect()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS samples (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                ts        INTEGER NOT NULL,
                device_id TEXT NOT NULL,
                metric    TEXT NOT NULL,
                value     REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_samples_lookup
                ON samples (device_id, metric, ts);

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        conn.commit()


# ---------- settings ----------

def set_setting(key, value):
    with _lock:
        conn = _connect()
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
        conn.commit()


def get_setting(key, default=None):
    with _lock:
        conn = _connect()
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row[0])
    except ValueError:
        return default


def all_settings():
    with _lock:
        conn = _connect()
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    result = {}
    for k, v in rows:
        try:
            result[k] = json.loads(v)
        except ValueError:
            result[k] = v
    return result


# ---------- samples ----------

# State cache for change-only sampling: {(device_id, metric): last value
# written}. A sample row is only inserted when the value differs from the
# last one written (strict comparison, no deadband). Starts empty, so the
# first observation of each (device, metric) always logs; it resets on app
# restart.
_change_state = {}
_change_state_guard = threading.Lock()


def record_status(device_id, status):
    """Extracts sampled metrics from a device status dict and stores them.

    Change-only: a (device, metric) sample is written only when its value
    differs from the last value written, so steady readings produce at most
    one row per session instead of one per minute.
    """
    ts = int(time.time())
    rows = []
    with _change_state_guard:
        for metric in SAMPLED_METRICS:
            val = status.get(metric)
            if isinstance(val, bool):
                val = 1 if val else 0
            if not isinstance(val, (int, float)):
                continue
            key = (device_id, metric)
            if _change_state.get(key) == val:
                continue
            _change_state[key] = val
            rows.append((ts, device_id, metric, float(val)))
    if not rows:
        return
    with _lock:
        conn = _connect()
        conn.executemany(
            "INSERT INTO samples (ts, device_id, metric, value) VALUES (?, ?, ?, ?)",
            rows,
        )
        conn.commit()


def record_metric(device_id, metric, value, ts=None):
    ts = ts or int(time.time())
    with _lock:
        conn = _connect()
        conn.execute(
            "INSERT INTO samples (ts, device_id, metric, value) VALUES (?, ?, ?, ?)",
            (int(ts), device_id, metric, float(value)),
        )
        conn.commit()


def get_series(device_id, metric, since_seconds=86400):
    cutoff = int(time.time()) - since_seconds
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT ts, value FROM samples "
            "WHERE device_id=? AND metric=? AND ts>=? ORDER BY ts",
            (device_id, metric, cutoff),
        ).fetchall()
    return [{"t": t, "v": v} for t, v in rows]


def get_device_series(device_id, since_seconds=86400):
    """All metrics for a device, grouped: {metric: [{t, v}, ...]}."""
    cutoff = int(time.time()) - since_seconds
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT metric, ts, value FROM samples "
            "WHERE device_id=? AND ts>=? ORDER BY ts",
            (device_id, cutoff),
        ).fetchall()
    out = {}
    for metric, t, v in rows:
        out.setdefault(metric, []).append({"t": t, "v": v})
    return out


def prune():
    cutoff = int(time.time()) - RETENTION_DAYS * 86400
    with _lock:
        conn = _connect()
        conn.execute("DELETE FROM samples WHERE ts<?", (cutoff,))
        conn.commit()


def get_hourly_energy_profile(device_id, metric="totalEnergyKwh", days_back=8):
    """Computes hourly energy consumption (kWh used within each clock hour,
    in local time) from a monotonically-increasing cumulative energy
    counter (e.g. a Shelly EM's lifetime Wh reading).

    Returns:
      {
        "today":  [kWh for hour 0, hour 1, ... up to the current hour],
        "yesterday": [kWh for all 24 hours of yesterday] (values may be
                      None where there's no data, e.g. before the meter
                      was added),
        "average": [24 values: average hourly usage across all available
                    historical days (excluding today), None if no data],
        "todayTotalKwh": total consumed since local midnight today, or
                          None if we don't have a reading from around then,
      }
    """
    now = time.time()
    window_start = now - (days_back + 1) * 86400
    month_start = _month_start_ts(now)
    prev_month_start = _prev_month_start_ts(month_start)
    # The month-to-date and previous-month comparisons below need samples
    # back to the 1st of the previous month, which can be further back
    # than the days_back window (e.g. day 20 of the month with the default
    # days_back=8). Query from whichever is earliest so the recent-days
    # series, month-to-date total, and previous-month comparison all have
    # the data they need.
    query_start = min(window_start, prev_month_start)
    with _lock:
        conn = _connect()
        rows = conn.execute(
            "SELECT ts, value FROM samples WHERE device_id=? AND metric=? AND ts>=? ORDER BY ts",
            (device_id, metric, int(query_start)),
        ).fetchall()

    empty = {
        "today": [],
        "yesterday": [],
        "average": [],
        "todayTotalKwh": None,
        "todayTotalPartial": False,
        "todayCostEur": None,
        "monthCostEur": None,
        "monthTotalKwh": None,
        "previousMonthToDateKwh": None,
        "previousMonthToDateCostEur": None,
        "previousMonthTotalKwh": None,
        "previousMonthTotalCostEur": None,
        "previousMonthDataPartial": True,
    }
    if not rows:
        return empty

    timestamps = [r[0] for r in rows]
    values = [r[1] for r in rows]

    def value_at(ts):
        """Last known cumulative reading at or before `ts` (carries forward
        across gaps), or None if we have no data that far back yet.
        """
        idx = bisect.bisect_right(timestamps, ts) - 1
        if idx < 0:
            return None
        return values[idx]

    def day_start_ts(days_ago):
        """Epoch seconds for local midnight `days_ago` days before today."""
        lt = time.localtime(now)
        midnight_today = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        return midnight_today - days_ago * 86400

    def hourly_series_for_day(days_ago, hours):
        start = day_start_ts(days_ago)
        series = []
        for h in range(hours):
            hour_start = start + h * 3600
            v0 = value_at(hour_start)
            v1 = value_at(start + (h + 1) * 3600)
            series.append(round(v1 - v0, 3) if v0 is not None and v1 is not None else None)
        return series

    def hourly_cost_series_for_day(days_ago, hours):
        start = day_start_ts(days_ago)
        series = []
        for h in range(hours):
            hour_start = start + h * 3600
            v0 = value_at(hour_start)
            v1 = value_at(start + (h + 1) * 3600)
            kwh = round(v1 - v0, 3) if v0 is not None and v1 is not None else None
            series.append(_cost_for_hour(hour_start, kwh))
        return series

    current_hour = time.localtime(now).tm_hour
    today_series = hourly_series_for_day(0, current_hour + 1)
    yesterday_series = hourly_series_for_day(1, 24)
    today_cost_series = hourly_cost_series_for_day(0, current_hour + 1)
    yesterday_cost_series = hourly_cost_series_for_day(1, 24)

    # Average per hour-of-day across all complete historical days available
    # (excludes today, which is necessarily partial).
    hourly_sums = [0.0] * 24
    hourly_counts = [0] * 24
    for days_ago in range(1, days_back + 1):
        for h, v in enumerate(hourly_series_for_day(days_ago, 24)):
            if v is not None:
                hourly_sums[h] += v
                hourly_counts[h] += 1
    average_series = [
        round(hourly_sums[h] / hourly_counts[h], 3) if hourly_counts[h] else None
        for h in range(24)
    ]

    today_start_value = value_at(day_start_ts(0))
    today_partial = False
    if today_start_value is None:
        # No reading from before local midnight yet (e.g. this metric only
        # started being sampled partway through today) - fall back to the
        # earliest sample we have *today*, if any, and flag the total as a
        # partial/lower-bound figure rather than reporting nothing at all.
        today_start_idx = bisect.bisect_left(timestamps, day_start_ts(0))
        if today_start_idx < len(timestamps):
            today_start_value = values[today_start_idx]
            today_partial = True

    today_total = round(values[-1] - today_start_value, 3) if today_start_value is not None else None

    today_cost = None
    if today_total is not None:
        today_cost = 0.0
        for cost in today_cost_series:
            if cost is not None:
                today_cost += cost
        today_cost = round(today_cost, 2)

    month_day_count = max(1, time.localtime(now).tm_mday)
    month_kwh, month_cost, month_has = _month_kwh_and_cost(
        timestamps, values, month_start, month_day_count, now_cap=now
    )
    if not month_has:
        month_kwh = None
        month_cost = None

    # Previous month, for comparison: both the same elapsed-day range as
    # this month so far (apples-to-apples "month-to-date" comparison), and
    # the previous month's full total (may be unavailable/partial if it
    # falls outside the retention window - RETENTION_DAYS is set generously
    # to make this available in the common case).
    prev_lt = time.localtime(prev_month_start)
    prev_month_days = calendar.monthrange(prev_lt.tm_year, prev_lt.tm_mon)[1]

    prev_to_date_kwh, prev_to_date_cost, prev_to_date_has = _month_kwh_and_cost(
        timestamps, values, prev_month_start, month_day_count, now_cap=None
    )
    prev_total_kwh, prev_total_cost, prev_total_has = _month_kwh_and_cost(
        timestamps, values, prev_month_start, prev_month_days, now_cap=None
    )
    # If our earliest sample for this metric is after the previous month
    # started, some of the previous month's usage was already pruned (or
    # predates when this metric started being sampled) - flag it so the UI
    # can show the comparison as incomplete rather than misleadingly exact.
    previous_month_partial = timestamps[0] > prev_month_start

    def total_cost_for_series(series):
        total = 0.0
        has_any = False
        for cost in series:
            if cost is not None:
                total += cost
                has_any = True
        return round(total, 2) if has_any else None

    yesterday_cost = total_cost_for_series(yesterday_cost_series)
    average_cost = None
    average_cost_values = []
    for days_ago in range(1, days_back + 1):
        day_total = total_cost_for_series(hourly_cost_series_for_day(days_ago, 24))
        if day_total is not None:
            average_cost_values.append(day_total)
    if average_cost_values:
        average_cost = round(sum(average_cost_values) / len(average_cost_values), 2)

    return {
        "today": today_series,
        "yesterday": yesterday_series,
        "average": average_series,
        "todayTotalKwh": today_total,
        "todayTotalPartial": today_partial,
        "todayCostEur": today_cost,
        "monthCostEur": month_cost,
        "monthTotalKwh": month_kwh,
        "previousMonthToDateKwh": prev_to_date_kwh if prev_to_date_has else None,
        "previousMonthToDateCostEur": prev_to_date_cost if prev_to_date_has else None,
        "previousMonthTotalKwh": prev_total_kwh if prev_total_has else None,
        "previousMonthTotalCostEur": prev_total_cost if prev_total_has else None,
        "previousMonthDataPartial": previous_month_partial,
        "yesterdayCostEur": yesterday_cost,
        "averageCostEur": average_cost,
        "dayTariffEurPerKwh": DAY_TARIFF_EUR_PER_KWH,
        "nightTariffEurPerKwh": NIGHT_TARIFF_EUR_PER_KWH,
    }
