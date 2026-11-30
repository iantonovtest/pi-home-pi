# Power meter (Shelly EM)

Id: `power_meter`. Whole-home meter - basis for energy_bill, load_profile, peak_report.

## Fields
totalPower (W, whole-home), totalEnergyKwh (CUMULATIVE - take deltas for usage, never the absolute value), channels[] (per-channel W).

## Notes
Tariff-weighted cost (day 0.151392 / night 0.090228 EUR/kWh) - use `mcp_home_db_energy_bill` instead of hand-rolling.
