# Ventilation

Id: `ventilation`.

## Fields
temperatureC, humidityPct, mode (auto/manual), on, inOffCycle, offCycleRemainingMin, fanRuntimeMin, speedHigh.

## Control
`mcp_home_control_set_mode` (auto/manual). The fan runs in bursts with scheduled off cycles (inOffCycle/offCycleRemainingMin).
