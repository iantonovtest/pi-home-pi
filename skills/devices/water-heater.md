# Water heater

Id: `water_heater`. Controller: 192.168.100.15 (MAC CC:50:E3:0F:08:23; config.json updated 2026-12-01).

## Fields
tempC (tank), setpoint, heaterOn, callingForHeat, pwmEnabled/pwmDutyPct/pwmOnSec/pwmOffSec (pulsed element control), effEnabled/effSetpoint (efficiency schedule), activeSlot, useSchedule, hysteresis, schedule (array of 6 slots, 10-min cached, added 2026-12-01).

## Schedule
Controller runs 6 slots (hour, minute, setpoint, enabled). Currently active: 04:00/60, 06:00/49, 12:00/20, 23:30/49 (°C). A slot holds its setpoint until the next enabled slot, wrapping at midnight (23:30-04:00 runs at 49). `useSchedule=true` → slot setpoints govern (effSetpoint); `false` → manual setpoint governs. Dashboard card Auto/Manual buttons toggle `useSchedule` (they are no-ops if sent as `mode`).

## Dashboard graph
24 h chart: temp line, dashed setpoint, orange bands = heater-on intervals from `onRuns` (explicit [start,end,inferred?] triples; inferred=1 is rendered hatched = the controller heaterOn flag missed the run, detected from the tempC series via _infer_heater_runs() (rising >= 1.2 C per 10 min, sustained total >= 3 C, no overlap with a recorded run; seen 2026-12-01: 04:00 and 23:30 slot heat-ups never toggled the flag) — change-only storage means per-point `on` flags are sparse), schedule = yellow dotted step line across the plot (a slot set at H:M holds until the next enabled slot, wrapping at midnight; before the first slot of a day the previous day’s last slot governs; the amber dashed setpoint line is manual-mode only). `get_history()` returns `{history, onRuns, days}`; app.py history endpoint returns it unwrapped.

## Weekly learned schedule (2026-12-07)
`water_heater_weekly.py` + `GET /api/devices/water_heater/waterheater/weekly?basis=temp|element` (30-min server cache per basis; response: `grid` 7x24, `gridKind` (`dTC`/`onMin`), `dowSeen`, `weekly[].slots` (+ `draws`, `avgRecMin` on temp basis), `currentSlots`, `method`). Two learning bases over ~84 days of history:
- `basis=temp` (default) — WATER DRAWS: draw sessions detected on `tempC` (drop ≥2.5 °C within 30 min of a local peak), followed to trough then to recovery (back within 1 °C of the active effSetpoint/setpoint via the change-only series). Grid = ΔT per weekday-hour occurrence (ΔT ∝ volume drawn); each session also yields recovery time (trough→target). Learned mean reheat rate (ΔT/recovery, ~0.5 °C/min with 1.5x safety headroom, clamped 30–240 min) sizes the boost offset: boost slot starts (boost−45)/rate min before the window. Heavy window (60 °C boost) = peak hour ≥8 °C/occ. Validated 2026-12-07: 172 sessions/84 d ≈ 2/day, median draw 5.1 °C (p90 35), median reheat 33 min.
- `basis=element` — heaterOn on-minutes per weekday-hour occurrence (on-runs from change-only flips; open run closes at now). Boost offset fixed 60 min; heavy = ≥15 min/occ peak.
Window detection (shared): peak hour ≥ max(floor, 1.5x weekday all-hour average) AND ≥25% of day max; adjacent/1-h-bridged peaks merge; top-2 windows/day → slots = 00:00 eco 45 + boost + return 45 (60 min after window end) ≤ 5 slots. The ESP controller has NO weekday awareness — the card shows one weekday at a time to apply; a `▲` marks a day whose generated slots differ from the live controller schedule. Card: `static/src/cards/waterHeaterAdvanced.js` (raw `fetch`, 10-min client cache per basis; `api.js` has no generic `api()` — use raw fetch) with a Water Draws / Element Time toggle; rendered by `render.js` directly under the `waterheater` card; CSS classes `.water-heater-advanced` / `.wfa-*` (incl. `.wfa-toggle*`) in `style.css`.

## Daily push of learned slots (2026-12-08)
`water_heater_weekly.apply_weekday(device, device_id, dow, basis, source)` is the single push path (cron + manual share it, serialized by a lock). It reads today's enabled slots from `device.status()["schedule"]`, recomputes `weekly_profile()` for that basis, pushes `weekly[dow].slots` via `device.set_schedule()` (POSTs a 6-slot array to the ESP `/api/schedule` — missing slots padded as disabled, setpoint validated 0–75), then `device.apply(use_schedule=True)` and persists the last push to `water_heater_last_push.json` (gitignored; read back via `load_last_push()`).
- Cron: `automations/water_heater_weekly_push.py` (`WaterHeaterWeeklyPush`, registered in `automations/__init__.py`), daily 00:05 for `datetime.now().weekday()` (0=Mon), basis `temp`. Change time/basis in `AUTOMATIONS` or comment it out to disable.
- Manual: `POST /api/devices/water_heater/waterheater/weekly/apply` body `{dow?, basis?}` (dow omitted = today) → `{"applied", "status"}`; `GET` on the same URL → `{"lastPush"}`.
- Card (`waterHeaterAdvanced.js`): "push today" button + per-weekday "push" buttons (confirm dialog, disables all while in flight, refetches on completion) and a "Push to controller" row showing the last push (timestamp, weekday, source, slots). `day.dow`/`day.name`/`day.slots` are the payload keys; CSS `.wfa-pushbtn`, `.wfa-pushrow`, `.wfa-pushinfo`.

## Control
`mcp_home_control_set_waterheater` - setpoint, eff schedule, pwm. Ask before setting unusual setpoints (safety trip at 75 C).

## Energy
ESP tracks element on-seconds itself and reports per-day `{daysAgo, onSeconds, kWh}` via `/api/history` (app exposes it as `get_waterheater_usage` / `GET /api/devices/water_heater/waterheater/usage`). `kWh = onSeconds x elementWatts / 3600` exactly (e.g. 3149 s x 3223 W -> 2.819 kWh, verified 2026-12-01). `elementWatts` (set heater power; live value 3223) comes from the ESP's `/api/status` — it is NOT in the Pi config.json.

**Pitfall (verified 2026-12-01):** onSeconds only accumulates the ON phases of pulsed/PWM operation (pwmOnSec/pwmOffSec = 15/45 s = 25 % duty, constant). Full-power runs (SSR latched, `heaterOn=1`) do NOT tick this counter, so `energyTodayKWh` under-reports: that day the ESP reported 3149 s / 2.819 kWh while the Shelly EM showed roughly ~2x the element contribution (duty heat-ups + four full-power reheat runs after the 06:20 draw). The Shelly EM `power_meter.totalEnergyKwh` is the ground truth; meter-measured element draw: ~0.8-1.0 kW extra at 25 % duty, ~+2.5 kW house load in full-power mode. `mcp_home_db_water_heater_report` is independent of the ESP counter (computed from DB heaterOn/pwmDutyPct/meter samples).
