# Water heater

Id: `water_heater`. Controller: 192.168.100.15 (MAC CC:50:E3:0F:08:23; config.json updated 2026-12-01).

## Fields
tempC (tank), setpoint, heaterOn, callingForHeat, pwmEnabled/pwmDutyPct/pwmOnSec/pwmOffSec (pulsed element control), effEnabled/effSetpoint (efficiency schedule), activeSlot, useSchedule, hysteresis, schedule (array of 6 slots, 10-min cached, added 2026-12-01).

## Schedule
Controller runs 6 slots (hour, minute, setpoint, enabled). Currently active: 04:00/60, 06:00/49, 12:00/20, 23:30/49 (°C). A slot holds its setpoint until the next enabled slot, wrapping at midnight (23:30-04:00 runs at 49). `useSchedule=true` → slot setpoints govern (effSetpoint); `false` → manual setpoint governs. Dashboard card Auto/Manual buttons toggle `useSchedule` (they are no-ops if sent as `mode`).

## Dashboard graph
24 h chart: temp line, dashed setpoint, orange bands = heater-on intervals from `onRuns` (explicit [start,end,inferred?] triples; inferred=1 is rendered hatched = the controller heaterOn flag missed the run, detected from the tempC series via _infer_heater_runs() (rising >= 1.2 C per 10 min, sustained total >= 3 C, no overlap with a recorded run; seen 2026-12-01: 04:00 and 23:30 slot heat-ups never toggled the flag) — change-only storage means per-point `on` flags are sparse), schedule = yellow dotted step line across the plot (a slot set at H:M holds until the next enabled slot, wrapping at midnight; before the first slot of a day the previous day’s last slot governs; the amber dashed setpoint line is manual-mode only). `get_history()` returns `{history, onRuns, days}`; app.py history endpoint returns it unwrapped.

## Control
`mcp_home_control_set_waterheater` - setpoint, eff schedule, pwm. Ask before setting unusual setpoints (safety trip at 75 C).

## Energy
estKwh = duty x ~2000 W (rated wattage unconfirmed; inferred draw ~1897 W). Use `mcp_home_db_water_heater_report` (pass heater_wattage to get estKwh).
