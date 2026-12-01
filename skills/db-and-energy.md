# Database & energy

## Schema
`samples(ts INTEGER unix, device_id TEXT, metric TEXT, value REAL)` - SQLite WAL at `~/pi-home/home.db`. Huge (3.5M+ rows); always LIMIT.

## Tariffs (EUR/kWh)
Day 0.151392 / Night 0.090228. The tools apply the split; don't hand-roll costs.

## Purpose-built tools (prefer over raw query)
| Tool | Use for |
|---|---|
| `load_profile(days=14)` | whole-home load: perDay avgW/peakW/kwh, 15-min buckets (days<=7), night baseline, tariff split |
| `energy_bill(days=30)` | meter-based kWh + EUR cost per day, previous-period comparison |
| `water_heater_report(days=14, heater_wattage=2000)` | heater onPct/cycles/tank stats; estKwh only when wattage passed |
| `ac_report(days=7)` | per-unit onPct/onHours (from `on` metric) + system energy |
| `ac_overlap_report(days=14)` | how often 2-3 ACs run simultaneously (wasted multi-split capacity) |
| `peak_report(days=30, top_n=10)` | top 15-min power peaks with heaterOn/acOn context |

Raw tools too: `query`, `list_tables`, `describe_table`, `known_devices`, `known_metrics`, `metrics_by_device`, `device_history`, `climate_history`.

## Multi-split AC rule (user-confirmed)
All three Daikin units share ONE outdoor compressor. `compressorFreq` and `todayEnergyKwhEstimate` are the SAME combined system value reported by every unit; only `ac_dnevna` (`primary_compressor_sensor: true` in config.json) persists them - the sampler pops them from the other two. NEVER sum energy/compressor across AC units; treat as system-level. AC on/off is still per-room.

## Metrics that only exist since 2026-11-30
- `on` (0/1, every device, every ~60-120 s) - duty-cycle basis.
- `todayEnergyKwhEstimate` (kWh, ac_dnevna only, resets local midnight) - AC system energy.

## Water-heater energy
estKwh = duty cycle x rated wattage. Rated wattage UNCONFIRMED (2000 W used; inferred draw ~1897 W from power-meter delta).

## Sampling: change-only (since 2026-12-01, commit 6094c41)
`store.py` writes a row only when a metric's value CHANGES from the last stored value (per device+metric; reset on service restart). No deadband, no heartbeat. Steady metrics write ~1 row until they move; fluctuating ones (totalPower, totalEnergyKwh) write every cycle. Row volume down ~86%.
**Consequence:** row count is NOT time. Never compute on-time/duty by counting rows or assuming 60 s/row.

## Reports: time-weighted (commit 2a9aa2f)
`agent/db_server.py` computes on-time with step/last-value interpolation via `_on_seconds(series, t0, t1)`: each sample holds its value until the next sample; state before the first sample is assumed off. Correct for sparse change-only rows AND the legacy ~60 s/row history (pre-2026-12-01). onPct / onHours / cycles / avgCycleMin / estKwh / perDay in `water_heater_report` and `ac_report` are all time-weighted. `inferredDrawW` and `avgDutyPct` keep sample/bucket semantics (still valid).
MCP note: `agent/db_server.py` runs as a long-lived process - after editing it, kill the process(es) (`ps aux | grep db_server`) and the MCP client respawns it with new code.

## History de-duplicated (2026-12-01)

The pre-change-only history (2026-08-26..2026-11-30, ~1 row/min) was
rewritten in place to change-only format: consecutive duplicate values per
(device_id, metric) collapsed to one row (same semantics as the store.py
gate). Result: 3,550,618 -> 582,704 rows; file 261 MiB -> 45 MiB after
VACUUM. All on-time/duty/energy reports verified unchanged afterwards.
Full pre-dedup backup kept at /var/tmp/home.db.pre_histdedup (safe to
delete once confirmed). Note: avgDutyPct is null where the duty metric is
absent (e.g. Shelly water heater) — expected.
