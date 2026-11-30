# Air purifier (Xiaomi)

Id: `air_purifier`.

## Fields
aqi, motorSpeed (RPM), mode, filterLifeRemainingPct, filterHoursUsed, favoriteLevel/favoriteRpm, led/ledBrightness, childLock, buzzer, temperature, humidity, online.

## Control
`mcp_home_control_set_purifier` (mode / fan level).

## Notes
Real device token lives in config.json (git-ignored); the docstring in `devices/air_purifier_device.py` carries a redacted placeholder - do not "restore" it with the real token.
