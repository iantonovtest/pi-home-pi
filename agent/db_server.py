"""MCP server exposing read-only access to the home.db SQLite database.

Spawned as a local stdio subprocess by agent/orchestrator.py. Can also be
run/tested standalone:

  python -m agent.db_server

Generic tools:
  list_tables, describe_table, known_metrics, known_devices,
  metrics_by_device, query

Purpose-built power-optimisation tools (preferred for energy questions -
they are time-bounded, index-friendly, and return compact pre-aggregated
answers instead of raw rows):
  load_profile, energy_bill, water_heater_report, ac_report,
  ac_overlap_report, peak_report

Data model notes:
  * The three Daikin ACs are ONE multi-split system sharing a single
    outdoor compressor. System energy is recorded once (on the unit
    flagged "primary_compressor_sensor" in config.json, currently
    ac_dnevna) as metric "todayEnergyKwhEstimate" (kWh since local
    midnight, resets daily). Never sum the ACs' energy - it is the same
    shared outdoor unit.
  * Metric "on" (0/1) is logged for every device. Note: "on" and
    "todayEnergyKwhEstimate" logging started 2026-11-30; before that
    date those metrics simply do not exist.
  * samples.id autoincrement, (ts, device_id, metric, value); index on
    (device_id, metric, ts). Sampled roughly every 60 s.
  * Retention is 95 days (store.py RETENTION_DAYS) - do not promise the
    model longer than that.
"""

import json
import os
import re
import sqlite3
import bisect
import statistics
import time
from datetime import datetime, timedelta, timezone

from mcp.server.mcpserver import MCPServer

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "home.db")

server = MCPServer(
    "home-db",
    instructions="Read-only access to the home automation SQLite database "
    "(time-series sensor/power samples and settings). Use the "
    "power-optimisation tools (load_profile, energy_bill, "
    "water_heater_report, ac_report, ac_overlap_report, peak_report) for "
    "energy questions - they are pre-aggregated and compact. query() "
    "results include a queriedAt timestamp; samples.ts values are "
    "historical, not real-time (use home-control's list_devices() for "
    "live state).",
)

# Deliberately conservative: only allow statements that cannot mutate data.
# Enforced in addition to opening the connection itself in SQLite's
# "mode=ro" (read-only) URI mode, so a bug in this regex isn't the only
# thing standing between the agent and a write.
_READ_ONLY_RE = re.compile(r"^\s*(select|pragma\s+table_info|with)\b", re.IGNORECASE)
_FORBIDDEN_RE = re.compile(r"\b(insert|update|delete|drop|alter|replace|attach|vacuum)\b", re.IGNORECASE)

DEFAULT_ROW_LIMIT = 20
MAX_ROW_LIMIT = 100
MAX_RESULT_CHARS = 4000

# Matches store.py so cost numbers agree with the web dashboard.
DAY_RATE_EUR_PER_KWH = 0.151392
NIGHT_RATE_EUR_PER_KWH = 0.090228
MAX_DAYS = 95  # store.py RETENTION_DAYS


def _day_start_hour(month, day):
    return 6 if month in (1, 2, 3, 11, 12) else 7


def _is_day_tariff(ts):
    lt = time.localtime(ts)
    start = _day_start_hour(lt.tm_mon, lt.tm_mday)
    return start <= lt.tm_hour < start + 16


def _connect():
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clamp_days(days) -> int:
    try:
        d = int(days)
    except (TypeError, ValueError):
        d = 14
    return max(1, min(d, MAX_DAYS))


def _series(conn, device_id, metric, t0, t1):
    """Fetch (ts, value) for one device+metric slice via the
    (device_id, metric, ts) index - the cheap path for this schema."""
    rows = conn.execute(
        "SELECT ts, value FROM samples WHERE device_id = ? AND metric = ? AND ts >= ? AND ts < ? ORDER BY ts",
        (device_id, metric, t0, t1),
    ).fetchall()
    return [(r["ts"], r["value"]) for r in rows]


def _on_seconds(series, t0, t1, threshold=0.5):
    """Seconds during [t0, t1] that the series was >= threshold, using
    step/last-value interpolation: each sample holds its value until the
    next sample. Correct for change-only (sparse) rows and for the legacy
    ~60s-per-row rows alike. State before the first sample is assumed off;
    the last sample holds until t1."""
    total = 0.0
    prev_ts = None
    prev_v = None
    for ts, v in series:
        if prev_ts is not None:
            lo = max(prev_ts, t0)
            hi = min(ts, t1)
            if hi > lo and prev_v >= threshold:
                total += hi - lo
        prev_ts = ts
        prev_v = v
    if prev_ts is not None:
        lo = max(prev_ts, t0)
        hi = t1
        if hi > lo and prev_v >= threshold:
            total += hi - lo
    return total


def _bucket_of(ts, bucket_sec):
    return (ts // bucket_sec) * bucket_sec


def _local_hour(ts):
    return time.localtime(ts).tm_hour


def _local_date(ts):
    lt = time.localtime(ts)
    return f"{lt.tm_year:04d}-{lt.tm_mon:02d}-{lt.tm_mday:02d}"


# ---------------------------------------------------------------------------
# Generic tools (unchanged behaviour)
# ---------------------------------------------------------------------------

@server.tool()
def list_tables() -> dict:
    """Lists all tables in the database."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        return {"queriedAt": _now_iso(), "tables": [r["name"] for r in rows]}
    finally:
        conn.close()


@server.tool()
def describe_table(table: str) -> dict:
    """Returns column info (name, type, nullable, default, pk) for a table."""
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", table):
        raise ValueError("Invalid table name.")
    conn = _connect()
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {"queriedAt": _now_iso(), "columns": [dict(r) for r in rows]}
    finally:
        conn.close()


@server.tool()
def known_metrics() -> dict:
    """Lists the distinct metric names stored in the samples table (e.g.
    tempC, totalEnergyKwh, heaterOn, compressorFreq, on,
    todayEnergyKwhEstimate) - useful context before writing a query().

    IMPORTANT: several devices use similarly-named but DIFFERENT metrics
    (e.g. the water heater's "tempC" vs. an AC unit's "indoorTempC" /
    "outdoorTempC" vs. the ventilation controller's "temperatureC" vs. the
    air purifier's "temperature") - this flat list does NOT tell you which
    device reports which metric. Call metrics_by_device() instead if you
    need to know which metric name applies to a specific device.
    """
    conn = _connect()
    try:
        rows = conn.execute("SELECT DISTINCT metric FROM samples ORDER BY metric").fetchall()
        return {"queriedAt": _now_iso(), "metrics": [r["metric"] for r in rows]}
    finally:
        conn.close()


@server.tool()
def known_devices() -> dict:
    """Lists the distinct device_id values that have samples recorded."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT DISTINCT device_id FROM samples ORDER BY device_id").fetchall()
        return {"queriedAt": _now_iso(), "deviceIds": [r["device_id"] for r in rows]}
    finally:
        conn.close()


@server.tool()
def metrics_by_device() -> dict:
    """Returns which metric names are actually recorded for each device_id,
    e.g. {"water_heater": ["effSetpoint", "heaterOn", "pwmDutyPct",
    "setpoint", "tempC"], "ac_dnevna": ["compressorFreq", "indoorTempC",
    "outdoorTempC", "targetTemp", ...], ...}.

    Call this BEFORE writing a query() WHERE clause on `metric` - metric
    names are not unique across devices (e.g. "tempC" is the water
    heater's reading, not an AC's; an AC's are "indoorTempC"/
    "outdoorTempC"), so guessing from known_metrics()'s flat list alone is
    unreliable.
    """
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT DISTINCT device_id, metric FROM samples ORDER BY device_id, metric"
        ).fetchall()
    finally:
        conn.close()
    by_device: dict[str, list[str]] = {}
    for row in rows:
        by_device.setdefault(row["device_id"], []).append(row["metric"])
    return {"queriedAt": _now_iso(), "metricsByDevice": by_device}


@server.tool()
def query(sql: str, limit: int = DEFAULT_ROW_LIMIT) -> dict:
    """Runs a read-only SQL query (SELECT/PRAGMA table_info/WITH only)
    against the database and returns up to `limit` rows (default 20, hard
    cap 100 - this is a 2M+ row table, so always add a WHERE/LIMIT/ORDER BY
    rather than relying on a large `limit` here). INSERT/UPDATE/DELETE/DROP
    and other mutating statements are rejected.

    DO NOT use this for "what is X right now" questions (current
    temperature, current power draw, is device Y on, etc.) - that live
    data is already in home-control's list_devices() result, which is far
    cheaper. This table is for history/trends over time only. For energy /
    power-consumption questions prefer the purpose-built tools:
    load_profile, energy_bill, water_heater_report, ac_report,
    ac_overlap_report, peak_report.

    The main table is `samples(id, ts, device_id, metric, value)`, where
    `ts` is a Unix epoch second and `value` is a float (booleans are stored
    as 1.0/0.0). The index is on (device_id, metric, ts) - always put both
    device_id AND metric in your WHERE clause together with a ts range.
    Use metrics_by_device() to find the exact metric name for a specific
    device (metric names are NOT unique/consistent across devices), and
    describe_table()/list_tables() for the `settings` table.

    IMPORTANT: `sql` is plain SQLite only. You CANNOT call other MCP tools
    (known_devices(), metrics_by_device(), etc.) from inside the SQL
    string - there is no such SQL function. Call those tools separately
    first, read their result, and then write literal values (e.g.
    `WHERE device_id = 'ac_dnevna' AND metric = 'outdoorTempC'`) into this
    query's `sql` argument yourself.

    Returns {"queriedAt": ..., "rows": [...], "rowCount": N, "truncated":
    bool}. Rows carry their own historical `ts` epoch column (when that
    sample was recorded) - queriedAt is just when this query itself ran,
    not when the underlying data changed. If the result would be too
    large for the model's context window, rows are dropped from the end
    and "truncated" is set to true - narrow your query (add a WHERE
    clause, aggregate, or lower `limit`) instead of assuming more rows
    exist than are shown.
    """
    if not _READ_ONLY_RE.match(sql):
        raise ValueError("Only read-only SELECT/PRAGMA table_info/WITH queries are allowed.")
    if _FORBIDDEN_RE.search(sql):
        raise ValueError("Query contains a forbidden (mutating) keyword.")
    if ";" in sql.strip().rstrip(";"):
        raise ValueError("Multiple statements are not allowed.")

    capped_limit = max(1, min(limit, MAX_ROW_LIMIT))
    conn = _connect()
    try:
        cursor = conn.execute(sql)
        rows = [dict(r) for r in cursor.fetchmany(capped_limit)]
    finally:
        conn.close()

    truncated = False
    while rows and len(json.dumps(rows)) > MAX_RESULT_CHARS:
        rows = rows[: max(1, len(rows) // 2)]
        truncated = True

    return {"queriedAt": _now_iso(), "rows": rows, "rowCount": len(rows), "truncated": truncated}


# ---------------------------------------------------------------------------
# Purpose-built power-optimisation tools
# ---------------------------------------------------------------------------

AC_IDS = ["ac_dnevna", "ac_detska", "ac_spalnya"]
PRIMARY_AC = "ac_dnevna"  # holds "primary_compressor_sensor": true in config.json
POWER_DEVICE = "power_meter"
POWER_METRIC = "totalPower"
ENERGY_METRIC = "totalEnergyKwh"
BUCKET_SEC = 15 * 60  # 15-minute aggregation everywhere, keeps results compact


@server.tool()
def load_profile(days: int = 14) -> dict:
    """Whole-home electricity load profile from the Shelly power meter
    (device power_meter, metric totalPower), aggregated into 15-minute
    buckets.

    Use for: where does the house's energy go, what is the quiet-hours
    (phantom/standby) load, typical daily shape, day/night tariff split.

    Returns:
      perDay: [{date, avgW, peakW, kwh, costEur}] for each full day
      buckets: [{startUtc, avgW, maxW}] - only included for days <= 7
        (kept compact for longer ranges)
      nightBaselineW: median 15-min avg power during local 00:00-05:00
        (approximate standby/phantom load)
      nightWasteKwhPerDay: what that baseline costs per day if it were 24h
      dayKwh / nightKwh / totalKwh / estCostEur: tariff-weighted over the
        range (day rate 0.151392, night 0.090228 EUR/kWh, day window
        7:00-23:00, 6:00-22:00 in winter months)
      peakBucket: {startUtc, maxW, avgW}
    """
    days = _clamp_days(days)
    now = int(time.time())
    t0 = now - days * 86400
    conn = _connect()
    try:
        series = _series(conn, POWER_DEVICE, POWER_METRIC, t0, now)
    finally:
        conn.close()
    if len(series) < 10:
        return {"error": f"not enough totalPower samples in the last {days} days"}

    buckets: dict[int, list[float]] = {}
    for ts, v in series:
        buckets.setdefault(_bucket_of(ts, BUCKET_SEC), []).append(v)

    out_buckets = []
    night_vals = []
    day_kwh = night_kwh = 0.0
    peak = (0, 0, 0)  # start, maxW, avgW
    per_day: dict[str, dict] = {}
    for b in sorted(buckets):
        vals = buckets[b]
        avg = sum(vals) / len(vals)
        mx = max(vals)
        out_buckets.append({"startUtc": datetime.fromtimestamp(b, timezone.utc).isoformat(timespec="seconds"),
                            "avgW": round(avg, 1), "maxW": round(mx, 1)})
        if mx > peak[1]:
            peak = (b, mx, avg)
        if 0 <= _local_hour(b) < 5:
            night_vals.append(avg)
        kwh_bucket = avg * BUCKET_SEC / 3_600_000.0  # W*s -> kWh
        if _is_day_tariff(b):
            day_kwh += kwh_bucket
        else:
            night_kwh += kwh_bucket
        e = per_day.setdefault(_local_date(b), {"avg_sum": 0.0, "n": 0, "peak": 0.0, "dk": 0.0, "nk": 0.0})
        e["avg_sum"] += avg
        e["n"] += 1
        e["peak"] = max(e["peak"], mx)
        if _is_day_tariff(b):
            e["dk"] += kwh_bucket
        else:
            e["nk"] += kwh_bucket

    perDay = [
        {
            "date": d,
            "avgW": round(e["avg_sum"] / e["n"], 1),
            "peakW": round(e["peak"], 1),
            "kwh": round(e["dk"] + e["nk"], 2),
            "costEur": round(e["dk"] * DAY_RATE_EUR_PER_KWH + e["nk"] * NIGHT_RATE_EUR_PER_KWH, 2),
        }
        for d, e in sorted(per_day.items())
    ]
    total_kwh = day_kwh + night_kwh
    est_cost = day_kwh * DAY_RATE_EUR_PER_KWH + night_kwh * NIGHT_RATE_EUR_PER_KWH

    return {
        "queriedAt": _now_iso(),
        "rangeDays": days,
        "perDay": perDay,
        "buckets": out_buckets if days <= 7 else None,
        "nightBaselineW": round(statistics.median(night_vals), 1) if night_vals else None,
        "nightWasteKwhPerDay": round(statistics.median(night_vals) * 24 / 1000, 2) if night_vals else None,
        "dayKwh": round(day_kwh, 2),
        "nightKwh": round(night_kwh, 2),
        "totalKwh": round(total_kwh, 2),
        "estCostEur": round(est_cost, 2),
        "peakBucket": {
            "startUtc": datetime.fromtimestamp(peak[0], timezone.utc).isoformat(timespec="seconds"),
            "maxW": round(peak[1], 1),
            "avgW": round(peak[2], 1),
        },
    }


@server.tool()
def energy_bill(days: int = 30) -> dict:
    """True meter consumption and cost from the Shelly EM's cumulative
    totalEnergyKwh (deltas, not an integration estimate), split by the
    day/night tariff exactly like the web dashboard does.

    Use for: what did the house actually consume/cost, day-vs-night
    energy mix (shifting load to the night tariff is worth
    ~0.06 EUR/kWh), how the last period compares to the one before.

    Returns:
      perDay: [{date, kwh, costEur}] (partial first/last days are fine)
      totals: {kwh, costEur, avgKwhPerDay, avgCostEurPerDay, dayKwh, nightKwh}
      previousPeriod: {days, kwh, costEur} - the equal-length period
        before this one
      change: {kwhDelta, kwhDeltaPct, costDeltaEur} vs previous period
    """
    days = _clamp_days(days)
    now = int(time.time())
    t0 = now - 2 * days * 86400 - 3600  # extra hour so each day's first delta has a base value
    conn = _connect()
    try:
        series = _series(conn, POWER_DEVICE, ENERGY_METRIC, t0, now)
    finally:
        conn.close()
    if len(series) < 10:
        return {"error": f"not enough totalEnergyKwh samples in the last {days} days"}

    # Hourly deltas (last sample of hour - first sample of hour); cost each
    # hour's kWh at the tariff of its starting hour - same convention as
    # store.py.
    hourly: dict[int, list] = {}
    for ts, v in series:
        h = (ts // 3600) * 3600
        hourly.setdefault(h, []).append((ts, v))

    cur_day: dict[str, dict] = {}
    prev_day: dict[str, dict] = {}
    day_kwh = night_kwh = 0.0
    for h in sorted(hourly):
        pts = sorted(hourly[h])
        if len(pts) < 2:
            continue
        kwh = pts[-1][1] - pts[0][1]
        if kwh <= 0:  # meter reset or gap
            continue
        cost = kwh * (DAY_RATE_EUR_PER_KWH if _is_day_tariff(h) else NIGHT_RATE_EUR_PER_KWH)
        if _is_day_tariff(h):
            day_kwh += kwh
        else:
            night_kwh += kwh
        day = _local_date(h)
        target = cur_day if h >= now - days * 86400 else prev_day
        e = target.setdefault(day, {"kwh": 0.0, "cost": 0.0})
        e["kwh"] += kwh
        e["cost"] += cost

    def pack(m):
        out = [{"date": d, "kwh": round(v["kwh"], 2), "costEur": round(v["cost"], 2)} for d, v in sorted(m.items())]
        return out

    perDay = pack(cur_day)
    tot_kwh = sum(v["kwh"] for v in cur_day.values())
    tot_cost = sum(v["cost"] for v in cur_day.values())
    pk = sum(v["kwh"] for v in prev_day.values())
    pc = sum(v["cost"] for v in prev_day.values())
    n_days = max(1, len(cur_day))

    return {
        "queriedAt": _now_iso(),
        "rangeDays": days,
        "perDay": perDay,
        "totals": {
            "kwh": round(tot_kwh, 2),
            "costEur": round(tot_cost, 2),
            "avgKwhPerDay": round(tot_kwh / n_days, 2),
            "avgCostEurPerDay": round(tot_cost / n_days, 2),
            "dayKwh": round(day_kwh, 2),
            "nightKwh": round(night_kwh, 2),
        },
        "previousPeriod": {"days": days, "kwh": round(pk, 2), "costEur": round(pc, 2)},
        "change": {
            "kwhDelta": round(tot_kwh - pk, 2),
            "kwhDeltaPct": round((tot_kwh - pk) / pk * 100, 1) if pk else None,
            "costDeltaEur": round(tot_cost - pc, 2),
        },
    }


@server.tool()
def water_heater_report(days: int = 14, heater_wattage: float = None) -> dict:
    """Water-heater behaviour and energy: how much it runs, how hard, and
    what that does to the tank temperature.

    Use for: is the heater cycling too much (tight hysteresis = many
    short cycles = wasted energy), is it fighting the setpoint
    (temperature oscillating above/below), rough draw estimate, and what
    the duty cycle costs. Pass heater_wattage (e.g. 2000 or 3000) to get
    an estimated kWh/cost from the PWM duty; without it the tool still
    reports an inferred draw from the whole-home meter (load difference
    while heating vs not).

    Returns:
      onPct / onHours: share of the period the heating element was on
      avgDutyPct: average PWM duty while on (pwmDutyPct)
      cycles: count of off->on transitions (high = aggressive cycling)
      avgCycleMin: mean minutes per on-cycle
      tank: {minC, avgC, maxC, timeAboveSetpointPct}
      setpointNow: last recorded setpoint
      inferredDrawW: avg whole-home power while heater on minus while off
        (rough, shared with other loads)
      estKwh / estCostEur: only when heater_wattage is given
      perDay: [{date, onHours, avgDutyPct}]
    """
    days = _clamp_days(days)
    now = int(time.time())
    t0 = now - days * 86400
    conn = _connect()
    try:
        on = _series(conn, "water_heater", "heaterOn", t0, now)
        duty = _series(conn, "water_heater", "pwmDutyPct", t0, now)
        temp = _series(conn, "water_heater", "tempC", t0, now)
        setpt = _series(conn, "water_heater", "setpoint", t0, now)
        power = _series(conn, POWER_DEVICE, POWER_METRIC, t0, now)
    finally:
        conn.close()
    if len(on) < 2:
        return {"error": f"no water_heater.heaterOn samples in the last {days} days"}

    # time-weighted on-fraction (step interpolation: each sample holds its
    # value until the next; works for change-only rows and legacy 60s rows)
    on_sec = _on_seconds(on, t0, now)
    on_frac = on_sec / max(now - t0, 1)
    on_hours = on_sec / 3600.0

    # cycles (time-weighted: an on-run lasts from its first on sample until
    # the next off sample, so sparse change-only rows measure true length)
    cycles = 0
    cycle_lens = []
    run_start = None
    for ts, v in on:
        if v >= 0.5:
            if run_start is None:
                run_start = ts
        elif run_start is not None:
            cycle_lens.append(ts - run_start)
            run_start = None
    if run_start is not None:
        cycle_lens.append(now - run_start)
    cycles = len(cycle_lens)

    duty_on = [v for _, v in duty if v is not None]
    temps = [v for _, v in temp if v is not None]
    setpoint_now = setpt[-1][1] if setpt else None
    above = 0.0
    if temps and setpoint_now is not None:
        above = _on_seconds(
            [(ts, 1.0 if v >= setpoint_now else 0.0) for ts, v in temp if v is not None],
            t0, now,
        ) / max(now - t0, 1) * 100

    # inferred draw: 15-min buckets, last heaterOn sample in bucket decides
    last_on_per_bucket: dict[int, float] = {}
    for ts, v in on:
        last_on_per_bucket[_bucket_of(ts, BUCKET_SEC)] = v
    bsum_on, bsum_off = [], []
    for ts, v in power:
        b = _bucket_of(ts, BUCKET_SEC)
        if last_on_per_bucket.get(b) is None:
            continue
        (bsum_on if last_on_per_bucket[b] >= 0.5 else bsum_off).append(v)
    inferred = None
    if len(bsum_on) > 10 and len(bsum_off) > 10:
        inferred = round(statistics.mean(bsum_on) - statistics.mean(bsum_off))

    est_kwh = est_cost = None
    if heater_wattage and heater_wattage > 0:
        # energy = wattage * on-time, tariff-weighted per on-segment.
        # heaterOn is the actual element state; each sample holds its value
        # until the next (step), so sparse change-only rows still measure
        # true element-on time at full wattage.
        kwh = 0.0
        cost = 0.0
        for i, (ts, v) in enumerate(on):
            if v < 0.5:
                continue
            seg = min(on[i + 1][0] if i + 1 < len(on) else now, now) - max(ts, t0)
            if seg <= 0:
                continue
            sample_kwh = heater_wattage * seg / 3_600_000.0
            kwh += sample_kwh
            cost += sample_kwh * (DAY_RATE_EUR_PER_KWH if _is_day_tariff(ts) else NIGHT_RATE_EUR_PER_KWH)
        est_kwh = round(kwh, 2)
        est_cost = round(cost, 2)

    duty_by_day: dict[str, list] = {}
    for ts, v in duty:
        if v is not None:
            duty_by_day.setdefault(_local_date(ts), []).append(v)
    # on-hours per local day: step-interpolated on-seconds within each
    # local-day window (catches short on-runs the 15-min bucketing missed)
    per_day_secs: dict[str, float] = {}
    _d = datetime.fromtimestamp(t0).replace(hour=0, minute=0, second=0, microsecond=0)
    while True:
        _day = _d.strftime("%Y-%m-%d")
        _start = int(_d.timestamp())
        _d = _d + timedelta(days=1)
        _end = int(_d.timestamp())
        if _start >= now:
            break
        per_day_secs[_day] = _on_seconds(on, max(_start, t0), min(_end, now))
    perDay = [
        {"date": d, "onHours": round(per_day_secs.get(d, 0.0) / 3600.0, 2),
         "avgDutyPct": round(sum(duty_by_day[d]) / len(duty_by_day[d]), 1) if d in duty_by_day else None}
        for d in sorted(set(list(per_day_secs) + list(duty_by_day)))
    ]

    return {
        "queriedAt": _now_iso(),
        "rangeDays": days,
        "onPct": round(on_frac * 100, 1),
        "onHours": round(on_hours, 1),
        "avgDutyPct": round(statistics.mean(duty_on), 1) if duty_on else None,
        "cycles": cycles,
        "avgCycleMin": round(statistics.mean(cycle_lens) / 60.0, 1) if cycle_lens else None,
        "tank": {
            "minC": round(min(temps), 1) if temps else None,
            "avgC": round(statistics.mean(temps), 1) if temps else None,
            "maxC": round(max(temps), 1) if temps else None,
            "timeAboveSetpointPct": round(above, 1),
        },
        "setpointNow": setpoint_now,
        "inferredDrawW": inferred,
        "estKwh": est_kwh,
        "estCostEur": est_cost,
        "perDay": perDay,
    }


@server.tool()
def ac_report(days: int = 7) -> dict:
    """Daikin multi-split AC system report.

    IMPORTANT: the three indoor units (ac_dnevna, ac_detska, ac_spalnya)
    share ONE outdoor compressor - energy is a SYSTEM quantity, not per
    unit. "todayEnergyKwhEstimate" is recorded once, on the primary unit
    (ac_dnevna, flagged in config.json), and resets at local midnight;
    the max per day is that day's system consumption. Logging of "on" and
    "todayEnergyKwhEstimate" started 2026-11-30 - before that date those
    metrics do not exist in the DB (use home-control's list_devices() for
    the current live estimate instead).

    Use for: which rooms actually get heated/cooled and for how long,
    compressor utilisation, system daily kWh and cost, indoor vs outdoor
    temperature spread (is the system working hard against a small delta?).

    Returns per unit:
      onPct / onHours (needs 'on' logging), indoor {avgC,minC,maxC},
      outdoorAvgC, targetNow, targetValues (distinct setpoints seen)
    and system:
      compressorAvgHz / compressorMaxHz (primary unit's sensor)
      dailyKwh: [{date, kwh, costEurEst}] from todayEnergyKwhEstimate
      note: explains missing history when logging has not started yet
    """
    days = _clamp_days(days)
    now = int(time.time())
    t0 = now - days * 86400
    conn = _connect()
    try:
        data = {
            d: {
                "on": _series(conn, d, "on", t0, now),
                "indoor": _series(conn, d, "indoorTempC", t0, now),
                "outdoor": _series(conn, d, "outdoorTempC", t0, now),
                "target": _series(conn, d, "targetTemp", t0, now),
            } for d in AC_IDS
        }
        data[PRIMARY_AC]["comp"] = _series(conn, PRIMARY_AC, "compressorFreq", t0, now)
        data[PRIMARY_AC]["kwh"] = _series(conn, PRIMARY_AC, "todayEnergyKwhEstimate", t0, now)
    finally:
        conn.close()

    units = {}
    for d in AC_IDS:
        dd = data[d]
        on_series = [(ts, v) for ts, v in dd["on"] if v is not None]
        on_sec = _on_seconds(on_series, t0, now)
        on_vals = [v for _, v in on_series]
        indoor = [v for _, v in dd["indoor"] if v is not None]
        outdoor = [v for _, v in dd["outdoor"] if v is not None]
        targets = [v for _, v in dd["target"] if v is not None]
        units[d] = {
            "onPct": round(on_sec / max(now - t0, 1) * 100, 1) if on_vals else None,
            "onHours": round(on_sec / 3600.0, 1) if on_vals else None,
            "indoor": {
                "avgC": round(statistics.mean(indoor), 1) if indoor else None,
                "minC": round(min(indoor), 1) if indoor else None,
                "maxC": round(max(indoor), 1) if indoor else None,
            },
            "outdoorAvgC": round(statistics.mean(outdoor), 1) if outdoor else None,
            "targetNow": targets[-1] if targets else None,
            "targetValues": sorted({round(v, 1) for v in targets}),
        }

    comp = [v for _, v in data[PRIMARY_AC]["comp"] if v is not None]
    daily: dict[str, float] = {}
    for ts, v in data[PRIMARY_AC]["kwh"]:
        if v is not None:
            daily[_local_date(ts)] = max(daily.get(_local_date(ts), 0.0), v)
    dailyKwh = [
        {"date": d, "kwh": round(v, 2), "costEurEst": round(v * DAY_RATE_EUR_PER_KWH, 2)}
        for d, v in sorted(daily.items())
    ]

    out = {
        "queriedAt": _now_iso(),
        "rangeDays": days,
        "multiSplit": "one outdoor compressor shared by all three units; energy is system-level",
        "units": units,
        "system": {
            "compressorAvgHz": round(statistics.mean(comp), 1) if comp else None,
            "compressorMaxHz": max(comp) if comp else None,
            "dailyKwh": dailyKwh or None,
        },
    }
    if not dailyKwh:
        out["system"]["note"] = ("todayEnergyKwhEstimate logging started 2026-11-30; history will "
                                 "accumulate from now. For the current live estimate use "
                                 "home-control's list_devices() (todayEstKwh/weekEstKwh fields).")
    return out


@server.tool()
def ac_overlap_report(days: int = 14) -> dict:
    """How many AC indoor units run at the same time, and what that does
    to whole-home power. Multi-split note: all indoor units draw from the
    same outdoor compressor, so '3 on' usually means the outdoor unit is
    working much harder - this is the main peak-demand driver in this
    house.

    Use for: staggering ACs (raise one room's setpoint 0.5-1 C, or time-
    box the third unit), quantifying the cost of all-three-on periods.

    Requires the 'on' metric (logging started 2026-11-30) - returns a
    clear note when there is not enough data yet.

    Returns:
      mixPct: {"0": x, "1": y, "2": z, "3": w} - share of 15-min buckets
      allThreeWindows: top 5 longest runs of all-3-on: {startUtc, endUtc,
        minutes, avgW, maxW}
      avgWByCount: {"0": avg whole-home W with 0 ACs on, "1": ..., "3": ...}
        (deltas approximate the compressor's incremental draw)
    """
    days = _clamp_days(days)
    now = int(time.time())
    t0 = now - days * 86400
    conn = _connect()
    try:
        on_series = {d: _series(conn, d, "on", t0, now) for d in AC_IDS}
        power = _series(conn, POWER_DEVICE, POWER_METRIC, t0, now)
    finally:
        conn.close()

    total_on_samples = sum(len(v) for v in on_series.values())
    if total_on_samples < 20:
        return {"queriedAt": _now_iso(), "note": (
            f"only {total_on_samples} 'on' samples in the last {days} days - per-AC on-state "
            "logging started 2026-11-30 and needs ~24h of data before overlap analysis works. "
            "In the meantime use load_profile()/peak_report() for whole-home peaks.")}

    # last 'on' value per AC per 15-min bucket
    last_on: dict[int, dict[str, float]] = {}
    for d in AC_IDS:
        for ts, v in on_series[d]:
            b = _bucket_of(ts, BUCKET_SEC)
            last_on.setdefault(b, {})[d] = v
    psum: dict[int, list[float]] = {}
    for ts, v in power:
        psum.setdefault(_bucket_of(ts, BUCKET_SEC), []).append(v)

    counts: list[tuple[int, int]] = []
    for b in sorted(last_on):
        vals = last_on[b]
        n = sum(1 for v in vals.values() if v >= 0.5)
        counts.append((b, n))

    mix = {0: 0, 1: 0, 2: 0, 3: 0}
    for _, n in counts:
        mix[n] += 1
    total_buckets = len(counts) or 1
    mix_pct = {str(k): round(v / total_buckets * 100, 1) for k, v in mix.items()}

    # runs of all-three-on
    runs = []
    start = None
    for b, n in counts:
        if n == 3:
            if start is None:
                start = b
        else:
            if start is not None:
                runs.append((start, b))
                start = None
    if start is not None:
        runs.append((start, counts[-1][0] + BUCKET_SEC))
    win = []
    for s, e in runs:
        bs = [b for b in range(s, e, BUCKET_SEC)]
        ps = [v for b in bs for v in psum.get(b, [])]
        if ps:
            win.append({
                "startUtc": datetime.fromtimestamp(s, timezone.utc).isoformat(timespec="seconds"),
                "endUtc": datetime.fromtimestamp(e, timezone.utc).isoformat(timespec="seconds"),
                "minutes": round((e - s) / 60),
                "avgW": round(statistics.mean(ps), 1),
                "maxW": round(max(ps), 1),
            })
    win.sort(key=lambda w: -w["minutes"])

    avg_by_count: dict[int, list[float]] = {}
    for b, n in counts:
        ps = psum.get(b, [])
        if ps:
            avg_by_count.setdefault(n, []).extend(ps)
    avg_w_by_count = {str(k): round(statistics.mean(v), 1) for k, v in sorted(avg_by_count.items()) if len(v) > 5}

    return {
        "queriedAt": _now_iso(),
        "rangeDays": days,
        "mixPct": mix_pct,
        "allThreeWindows": win[:5],
        "avgWByCount": avg_w_by_count,
    }


@server.tool()
def peak_report(days: int = 30, top_n: int = 10) -> dict:
    """The biggest whole-home power peaks and what was happening then.

    Use for: identifying what creates your peaks (water-heater element
    draw + AC compressor + other loads stacking) and whether peaks are
    brief spikes (harmless) or sustained (tariff/capacity concern).

    Returns top `top_n` 15-minute buckets by max power:
      [{startUtc, maxW, avgW, heaterOn (0/1 or null), acOn (count of
      indoor units on, null before on-logging), note}]
    plus context: {householdPeakW, nightBaselineW} so a peak's size can
    be judged against the quiet baseline.
    """
    days = _clamp_days(days)
    now = int(time.time())
    t0 = now - days * 86400
    top_n = max(1, min(int(top_n), 25))
    conn = _connect()
    try:
        power = _series(conn, POWER_DEVICE, POWER_METRIC, t0, now)
        heater_on = _series(conn, "water_heater", "heaterOn", t0, now)
        ac_on = {d: _series(conn, d, "on", t0, now) for d in AC_IDS}
    finally:
        conn.close()
    if len(power) < 10:
        return {"error": f"not enough totalPower samples in the last {days} days"}

    psum: dict[int, list[float]] = {}
    for ts, v in power:
        psum.setdefault(_bucket_of(ts, BUCKET_SEC), []).append(v)
    last_heater: dict[int, float] = {}
    for ts, v in heater_on:
        last_heater[_bucket_of(ts, BUCKET_SEC)] = v
    last_ac: dict[int, dict[str, float]] = {}
    for d in AC_IDS:
        for ts, v in ac_on[d]:
            last_ac.setdefault(_bucket_of(ts, BUCKET_SEC), {})[d] = v

    ranked = sorted(psum.items(), key=lambda kv: -max(kv[1]))[:top_n]
    peaks = []
    for b, vals in ranked:
        acs = last_ac.get(b, {})
        peaks.append({
            "startUtc": datetime.fromtimestamp(b, timezone.utc).isoformat(timespec="seconds"),
            "maxW": round(max(vals), 1),
            "avgW": round(statistics.mean(vals), 1),
            "heaterOn": last_heater.get(b),
            "acOn": (sum(1 for v in acs.values() if v >= 0.5) if acs else None),
        })

    night = [statistics.mean(v) for b, v in psum.items() if 0 <= _local_hour(b) < 5]
    return {
        "queriedAt": _now_iso(),
        "rangeDays": days,
        "peaks": peaks,
        "householdPeakW": round(max(max(v) for v in psum.values()), 1),
        "nightBaselineW": round(statistics.median(night), 1) if night else None,
    }


if __name__ == "__main__":
    server.run()
