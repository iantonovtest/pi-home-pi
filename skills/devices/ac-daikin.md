# Daikin AC (multi-split)

Ids: `ac_dnevna` (living room), `ac_detska` (kids room), `ac_spalnya` (bedroom). ONE shared outdoor compressor - energy rules in `db-and-energy.md`.

## Key live fields
indoorTempC, outdoorTempC, targetTemp, mode (auto/cold/hot/fan/auto_dry), fanRate (f_rate codes: "A"=auto, "B"=quiet, "3"-"7"=speeds 1-5 — the card sends these string codes verbatim), on, todayRuntimeMin, todayEnergyKwhEstimate (system-level, resets midnight), estimatedCostToday, weekEnergyKwhEstimate, dailyEnergyKwhEstimates[7], errorCode ("0" = ok), fanDir, wifiSsid.

## Control
No dedicated MCP tool; `availableCommands` is empty. Setpoint/mode changes go through the web UI card (`static/src/cards/aircon.js`) via its API endpoints - check the POST handlers in `devices/daikin_device.py` before scripting any change. Don't invent commands.

## DB metrics
Per unit: `on`, indoorTempC, outdoorTempC, targetTemp, mode, todayRuntimeMin. System-wide `compressorFreq` + `todayEnergyKwhEstimate` on ac_dnevna only (since 2026-11-30).
