# Robot vacuum (Mi family)

Id: `robot_vacuum`.

## Fields
state (Charging/Cleaning/...), battery, isPaused, fanSpeed/fanSpeedPreset (Silent/Standard/Medium/Turbo/Gentle/Auto), cleanTimeSec, cleanAreaM2, totalCleanCount/DurationSec/AreaM2, filterLeftPct, mainBrushLeftPct, sideBrushLeftPct, sensorLeftPct, error, mapSupported, inZoneCleaning, inSegmentCleaning.

## Control
`mcp_home_control_set_vacuum` - action start/pause/stop/return (plus fan-speed options).

## Notes
Map files live in `~/pi-home/vacuum_map/` (git-ignored). Check the *LeftPct fields before suggesting parts/service.
