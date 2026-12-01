# Power meter (Shelly EM)

Id: `power_meter`. Whole-home meter - basis for energy_bill, load_profile, peak_report.

## Fields
totalPower (W, whole-home), totalEnergyKwh (CUMULATIVE - take deltas for usage, never the absolute value), channels[] (per-channel W).

## Channels
Two CT channels: ch0 = apartment main (all consumption); ch1 = **reserved for washing machine/dryer monitoring** (user decision 2026-12-01 - do not assign to the water heater). As of 2026-12-01 ch1 reads 0 W / 0.0 kWh lifetime (no load has run since the CT was fitted). Caveat: the app persists only the SUM (totalPower/totalEnergyKwh) - per-channel samples are dropped, so per-cycle laundry stats would need a small driver/store change to persist ch1 separately.

## Notes
Tariff-weighted cost (day 0.151392 / night 0.090228 EUR/kWh) - use `mcp_home_db_energy_bill` instead of hand-rolling.
