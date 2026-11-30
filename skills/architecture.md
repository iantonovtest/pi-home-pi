# Architecture

- Pi: 192.168.100.18, user `ivo` (ed25519 key auth from the Hermes host), 32-bit ARM, Debian.
- Flask dashboard: `~/pi-home/app.py`, port 8080, runs as systemd service `home-control.service` (enabled).
- Device drivers: `~/pi-home/devices/*.py` - one class per device, registered in `~/pi-home/config.json` (git-ignored; base_url/token per device).
- A sampler in app.py polls every device every ~60-120 s and appends to the DB.
- History: `~/pi-home/home.db` (SQLite WAL). Table: `samples(ts INTEGER unix, device_id TEXT, metric TEXT, value REAL)` - 3.5M+ rows; always LIMIT.
- Hermes connects via two MCP servers (registered in `~/.hermes/config.yaml` on the Hermes host, launched over SSH stdio, run by the Pi's venv):
  - `home-control` - 20 tools: live device state + control (`mcp_home_control_*`), incl. generic `send_command(device_id, command)` for any device's `availableCommands`.
  - `home-db` - 12 purpose-built analytics tools (`mcp_home_db_*`); see `db-and-energy.md`.
- Web UI: `~/pi-home/static/` - ES modules, cards in `static/src/cards/*.js`, `static/src/api.js` (has `applyOptimistic()`), accent `#4caf50`.
- The old Ollama agent (`agent/orchestrator.py`, llama3.1:8b @ 192.168.100.201:11434, /agent tab) is RETIRED in favor of Hermes - do not resurrect it.
