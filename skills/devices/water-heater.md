# Water heater

Id: `water_heater`. Controller: 192.168.100.15 (MAC CC:50:E3:0F:08:23; config.json updated 2026-12-01).

## Fields
tempC (tank), setpoint, heaterOn, callingForHeat, pwmEnabled/pwmDutyPct/pwmOnSec/pwmOffSec (pulsed element control), effEnabled/effSetpoint (efficiency schedule), activeSlot, useSchedule, hysteresis, schedule (array of 6 slots, 10-min cached, added 2026-12-01).

## Schedule
Controller runs 6 slots (hour, minute, setpoint, enabled). Currently active: 04:00/60, 06:00/49, 12:00/20, 23:30/49 (°C). A slot holds its setpoint until the next enabled slot, wrapping at midnight (23:30-04:00 runs at 49). `useSchedule=true` → slot setpoints govern (effSetpoint); `false` → manual setpoint governs. Dashboard card Auto/Manual buttons toggle `useSchedule` (they are no-ops if sent as `mode`).

## Dashboard graph
24 h chart: temp line, dashed setpoint, orange bands = heater-on intervals from `onRuns` (explicit [start,end,inferred?] triples; inferred=1 is rendered hatched = the controller heaterOn flag missed the run, detected from the tempC series via _infer_heater_runs() (rising >= 1.2 C per 10 min, sustained total >= 3 C, no overlap with a recorded run; seen 2026-12-01: 04:00 and 23:30 slot heat-ups never toggled the flag) — change-only storage means per-point `on` flags are sparse), schedule = yellow dotted step line across the plot (a slot set at H:M holds until the next enabled slot, wrapping at midnight; before the first slot of a day the previous day’s last slot governs; the amber dashed setpoint line is manual-mode only). `get_history()` returns `{history, onRuns, days}`; app.py history endpoint returns it unwrapped.

## Weekly learned schedule (2026-12-07)
`water_heater_weekly.py` + `GET /api/devices/water_heater/waterheater/weekly` (30-min server cache; response: `grid` 7x24, `dowSeen`, `weekly[].slots`, `currentSlots`). Learns per-occurrence on-minutes per weekday from ~84 days of `heaterOn` transitions, then generates per-weekday slot sets (baseline 45° + boost 55° / heavy 60° ≥15 min/occ peak + return 45°, max 6 slots, window = peak hours ± bridging). The ESP controller has NO weekday awareness — the card shows one weekday at a time to apply; a `▲` marks a day whose generated slots differ from the live controller schedule. Card: `static/src/cards/waterHeaterAdvanced.js` (raw `fetch`, 10-min client cache; `api.js` has no generic `api()` — use raw fetch), rendered by `render.js` directly under the `waterheater` card; CSS classes `.water-heater-advanced` / `.wfa-*` in `style.css`.

## Control
`mcp_home_control_set_waterheater` - setpoint, eff schedule, pwm. Ask before setting unusual setpoints (safety trip at 75 C).

## Energy
ESP tracks element on-seconds itself and reports per-day `{daysAgo, onSeconds, kWh}` via `/api/history` (app exposes it as `get_waterheater_usage` / `GET /api/devices/water_heater/waterheater/usage`). `kWh = onSeconds x elementWatts / 3600` exactly (e.g. 3149 s x 3223 W -> 2.819 kWh, verified 2026-12-01). `elementWatts` (set heater power; live value 3223) comes from the ESP's `/api/status` — it is NOT in the Pi config.json.

**Pitfall (verified 2026-12-01):** onSeconds only accumulates the ON phases of pulsed/PWM operation (pwmOnSec/pwmOffSec = 15/45 s = 25 % duty, constant). Full-power runs (SSR latched, `heaterOn=1`) do NOT tick this counter, so `energyTodayKWh` under-reports: that day the ESP reported 3149 s / 2.819 kWh while the Shelly EM showed roughly ~2x the element contribution (duty heat-ups + four full-power reheat runs after the 06:20 draw). The Shelly EM `power_meter.totalEnergyKwh` is the ground truth; meter-measured element draw: ~0.8-1.0 kW extra at 25 % duty, ~+2.5 kW house load in full-power mode. `mcp_home_db_water_heater_report` is independent of the ESP counter (computed from DB heaterOn/pwmDutyPct/meter samples).
