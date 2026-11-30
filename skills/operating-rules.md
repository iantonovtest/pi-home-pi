# Operating rules

- Always call `mcp_home_control_list_devices` before acting; use the exact `id`s it returns.
- "What is X right now?" - answer from its LIVE fields, never from the DB.
- History/trends/averages - prefer the purpose-built `home-db` tools; raw `mcp_home_db_query` only with small LIMIT (10-20), the table is 3.5M+ rows.
- Metric names differ per device (`tempC` vs `indoorTempC` vs `temperatureC` vs `temperature`) - call `mcp_home_db_metrics_by_device` before writing WHERE clauses.
- Results carry `fetchedAt`/`queriedAt`; call `get_current_time` when recency matters and re-fetch if older than ~2 min.
- If the `mcp_home_control_*` / `mcp_home_db_*` tools are missing from the session, the user must run `/reload-mcp` or start a new session.
- Smallest change that satisfies the request; confirm in plain language what changed; ask before unsafe/expensive actions (e.g. very high water-heater setpoint).
