# skills/ - agent knowledge base for this home system

Small, self-contained files, one per subsystem. Read ONLY the file(s) your task needs - never the whole directory.

## How to use (agent)
1. Use the file map below to pick the right file.
2. Fetch it from the Pi: `ssh ivo@192.168.100.18 'cat ~/pi-home/skills/<file>'`
3. This directory is the SINGLE SOURCE OF TRUTH. When you learn something new, or find a fact stale, update the file here (commit + push per `ops.md`) - don't accumulate knowledge elsewhere.

## File map
| File | Read it when... |
|---|---|
| `operating-rules.md` | answering any device/data question |
| `architecture.md` | "how does X work", onboarding |
| `db-and-energy.md` | history, trends, energy, cost |
| `ops.md` | restarting the service, editing code, git |
| `devices/ac-daikin.md` | Daikin ACs |
| `devices/denon.md` | Denon (HEOS + AVR) |
| `devices/water-heater.md` | water heater |
| `devices/ventilation.md` | ventilation |
| `devices/air-purifier.md` | air purifier |
| `devices/vacuum.md` | robot vacuum |
| `devices/tv-bravia.md` | Sony TV |
| `devices/power-meter.md` | power meter / whole-home energy |
