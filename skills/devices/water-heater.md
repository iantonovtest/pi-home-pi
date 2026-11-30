# Water heater

Id: `water_heater`.

## Fields
tempC (tank), setpoint, heaterOn, callingForHeat, pwmEnabled/pwmDutyPct/pwmOnSec/pwmOffSec (pulsed element control), effEnabled/effSetpoint (efficiency schedule), activeSlot, useSchedule, hysteresis, safetyMaxC (75), safetyTrip, sensorFault, online.

## Control
`mcp_home_control_set_waterheater` - setpoint, eff schedule, pwm. Ask before setting unusual setpoints (safety trip at 75 C).

## Energy
estKwh = duty x ~2000 W (rated wattage unconfirmed; inferred draw ~1897 W). Use `mcp_home_db_water_heater_report` (pass heater_wattage to get estKwh).
