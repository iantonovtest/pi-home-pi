"""MCP server exposing application control by wrapping pi-home's own Flask
HTTP API. This re-uses all of the existing validation/device-driver logic
in app.py; this process just makes local HTTP calls to the already-running
dashboard server (http://127.0.0.1:8080 by default).

Spawned as a local stdio subprocess by agent/orchestrator.py. Can also be
run/tested standalone:

  python -m agent.control_server
"""

import os
from datetime import datetime, timezone

import requests

from mcp.server.mcpserver import MCPServer

BASE_URL = os.environ.get("PI_HOME_BASE_URL", "http://127.0.0.1:8080")

server = MCPServer(
    "home-control",
    instructions="Reads live status and controls all pi-home devices "
    "(aircon, TV, air purifier, vacuum, water heater, ventilation, power "
    "meter) via the dashboard's existing HTTP API. Every result includes a "
    "fetchedAt timestamp - call get_current_time() to know how old that "
    "is, since none of this data is pushed to you in real time.",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _with_timestamp(data):
    """Tags a tool result with when it was actually fetched/executed, so
    neither the model nor a human reading the debug log has to guess how
    fresh a piece of device status is. Call get_current_time() to get a
    "now" reference to compare this against.
    """
    if isinstance(data, list):
        return {"fetchedAt": _now_iso(), "items": data}
    if isinstance(data, dict):
        return {"fetchedAt": _now_iso(), **data}
    return {"fetchedAt": _now_iso(), "value": data}


# History endpoints (get_device_history/get_climate_history) proxy raw,
# uncapped time-series data from the Flask app - at a 60s sample
# interval, the default 24h window alone is up to 1440 points PER metric,
# which previously had no size guard at all (unlike db_server's query()).
# That's exactly the kind of context-window overflow that makes the model
# "forget" the original question and start describing the raw data
# instead of answering it. Cap every series found anywhere in the result
# to the most recent MAX_HISTORY_POINTS, recursively, since the shapes
# differ between tools (a flat list, a dict of per-metric lists, or
# get_climate_history's nested rooms/bathroom/outdoor/compressor dicts).
MAX_HISTORY_POINTS = 30
_SERIES_KEYS = ("series", "outdoor")


def _cap_series(obj) -> bool:
    """Mutates `obj` in place, trimming any list found under a "series" or
    "outdoor" key (or a bare list of {"t":..., "v":...}-shaped points) down
    to the most recent MAX_HISTORY_POINTS. Returns True if anything was
    actually trimmed.
    """
    truncated = False
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in _SERIES_KEYS and isinstance(value, list):
                if len(value) > MAX_HISTORY_POINTS:
                    obj[key] = value[-MAX_HISTORY_POINTS:]
                    truncated = True
            elif isinstance(value, (dict, list)):
                if _cap_series(value):
                    truncated = True
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                if _cap_series(item):
                    truncated = True
    return truncated


def _with_capped_history(data: dict) -> dict:
    truncated = _cap_series(data)
    if truncated:
        data["truncated"] = True
        data["truncationNote"] = (
            f"One or more series were capped to the most recent {MAX_HISTORY_POINTS} "
            "points to avoid overflowing your context window - lower since_seconds "
            "or request a single `metric` if you need a different window."
        )
    return data


def _get(path, params=None):
    resp = requests.get(f"{BASE_URL}{path}", params=params, timeout=15)
    resp.raise_for_status()
    return resp.json()


def _post(path, body=None):
    resp = requests.post(f"{BASE_URL}{path}", json=body or {}, timeout=20)
    resp.raise_for_status()
    return resp.json()


@server.tool()
def get_current_time() -> dict:
    """Returns the current date/time (UTC and the Pi's local time), as a
    reference point for how recent any fetchedAt timestamp from the other
    tools here actually is. Call this whenever recency matters (e.g. "is
    the AC on right now" vs. reasoning about history).
    """
    now_utc = datetime.now(timezone.utc)
    now_local = datetime.now()
    return {
        "utc": now_utc.isoformat(timespec="seconds"),
        "epochSeconds": int(now_utc.timestamp()),
        "local": now_local.isoformat(timespec="seconds"),
    }


@server.tool()
def list_devices() -> dict:
    """Returns live status for every configured device: id, name, cardType,
    on/off, and all device-specific fields (temps, setpoints, battery,
    etc.). Call this first to find device ids before controlling anything.
    The result's fetchedAt timestamp is when this snapshot was taken - it
    is not updated in real time after that.

    This is the right (and cheapest) tool for any "what is X right now"
    question - e.g. outdoorTempC/indoorTempC are right here on each
    aircon entry, tempC on the water heater, temperatureC on the
    ventilation controller. Do NOT go to home-db's query() for a current
    value; only use that (or get_device_history()) for history/trends.

    Large per-device payloads (the TV's full channel list and available
    command list, the power meter's raw power-history samples) are
    summarized here to keep this readable and avoid blowing the model's
    context window - use get_tv_channels()/get_device_history() for the
    full detail on those if you actually need it.
    """
    devices = _get("/api/devices")
    for device in devices:
        channels = device.get("channels")
        if isinstance(channels, list) and device.get("cardType") == "tv":
            device["channels"] = f"<{len(channels)} channels omitted - call get_tv_channels(device_id) for the full list>"
        commands = device.get("availableCommands")
        if isinstance(commands, list) and len(commands) > 20:
            device["availableCommands"] = f"<{len(commands)} commands omitted - call get_tv_channels(device_id) for the full list>"
        history = device.get("history")
        if isinstance(history, list) and len(history) > 10:
            device["history"] = f"<{len(history)} history points omitted - call get_device_history(device_id) for the full series>"
    return _with_timestamp(devices)


@server.tool()
def get_tv_channels(device_id: str) -> dict:
    """Returns the full channel list and available remote commands for a
    TV, omitted from list_devices() to save space. Use this before calling
    change_tv_channel() to find the right channel's uri.
    """
    devices = _get("/api/devices")
    for device in devices:
        if device.get("id") == device_id:
            return _with_timestamp({
                "channels": device.get("channels", []),
                "availableCommands": device.get("availableCommands", []),
            })
    raise ValueError(f"Unknown device_id: {device_id}")


@server.tool()
def toggle_device(device_id: str) -> dict:
    """Toggles a simple on/off device. Returns the device's status
    immediately after the change (fetchedAt = when that happened)."""
    return _with_timestamp(_post(f"/api/devices/{device_id}/toggle"))


@server.tool()
def turn_on(device_id: str) -> dict:
    """Turns a device on. Returns the device's status immediately after
    the change (fetchedAt = when that happened)."""
    return _with_timestamp(_post(f"/api/devices/{device_id}/on"))


@server.tool()
def turn_off(device_id: str) -> dict:
    """Turns a device off. Returns the device's status immediately after
    the change (fetchedAt = when that happened)."""
    return _with_timestamp(_post(f"/api/devices/{device_id}/off"))


@server.tool()
def set_mode(
    device_id: str,
    mode: str,
    speed_high: bool | None = None,
    fan_on: bool | None = None,
) -> dict:
    """Sets auto/manual mode for ventilation-style devices.

    mode must be 'auto' or 'manual'. speed_high/fan_on are only meaningful
    when switching to 'manual'.
    """
    body = {"mode": mode}
    if speed_high is not None:
        body["speedHigh"] = speed_high
    if fan_on is not None:
        body["fanOn"] = fan_on
    return _with_timestamp(_post(f"/api/devices/{device_id}/mode", body))


@server.tool()
def set_aircon(
    device_id: str,
    pow: bool | None = None,
    mode: str | None = None,
    temp: float | None = None,
    fan_rate: str | None = None,
    fan_dir: int | None = None,
) -> dict:
    """Controls a Daikin AC unit.

    mode: one of auto/cold/hot/dry/fan. fan_rate: A (auto), B (quiet), or
    3-7 (speed levels 1-5). fan_dir: 0 (stopped), 1 (vertical swing), 2
    (horizontal swing), 3 (both).
    """
    body = {}
    if pow is not None:
        body["pow"] = pow
    if mode is not None:
        body["mode"] = mode
    if temp is not None:
        body["temp"] = temp
    if fan_rate is not None:
        body["fanRate"] = fan_rate
    if fan_dir is not None:
        body["fanDir"] = fan_dir
    return _with_timestamp(_post(f"/api/devices/{device_id}/aircon", body))


@server.tool()
def set_purifier(
    device_id: str,
    pow: bool | None = None,
    mode: str | None = None,
    favorite_level: int | None = None,
    led: bool | None = None,
    buzzer: bool | None = None,
    child_lock: bool | None = None,
) -> dict:
    """Controls the air purifier. mode: one of auto/silent/favorite/fan.
    favorite_level: 0-14, only used in favorite mode.
    """
    body = {}
    if pow is not None:
        body["pow"] = pow
    if mode is not None:
        body["mode"] = mode
    if favorite_level is not None:
        body["favoriteLevel"] = favorite_level
    if led is not None:
        body["led"] = led
    if buzzer is not None:
        body["buzzer"] = buzzer
    if child_lock is not None:
        body["childLock"] = child_lock
    return _with_timestamp(_post(f"/api/devices/{device_id}/purifier", body))


@server.tool()
def set_vacuum(
    device_id: str,
    action: str | None = None,
    fan_speed: str | None = None,
    child_lock: bool | None = None,
    rooms: list[int] | None = None,
    zones: list[list[float]] | None = None,
) -> dict:
    """Controls the robot vacuum.

    action: one of start/pause/stop/home/spot/find. rooms: list of room ids
    to clean (from list_devices()'s "rooms" field). zones: list of
    [x1, y1, x2, y2, iterations] rectangles for a zoned clean.
    """
    body = {}
    if action is not None:
        body["action"] = action
    if fan_speed is not None:
        body["fanSpeed"] = fan_speed
    if child_lock is not None:
        body["childLock"] = child_lock
    if rooms is not None:
        body["rooms"] = rooms
    if zones is not None:
        body["zones"] = zones
    return _with_timestamp(_post(f"/api/devices/{device_id}/vacuum", body))


@server.tool()
def set_waterheater(
    device_id: str,
    enabled: bool | None = None,
    setpoint: float | None = None,
    hysteresis: float | None = None,
    use_schedule: bool | None = None,
    pwm: bool | None = None,
    pwm_on: int | None = None,
    pwm_off: int | None = None,
) -> dict:
    """Controls the water heater.

    setpoint: target temperature in Celsius, 20-65. use_schedule: True to
    follow the configured daily schedule (Auto), False to use `setpoint`
    directly regardless of schedule (Manual).
    """
    body = {}
    if enabled is not None:
        body["enabled"] = enabled
    if setpoint is not None:
        body["setpoint"] = setpoint
    if hysteresis is not None:
        body["hysteresis"] = hysteresis
    if use_schedule is not None:
        body["useSchedule"] = use_schedule
    if pwm is not None:
        body["pwm"] = pwm
    if pwm_on is not None:
        body["pwmOn"] = pwm_on
    if pwm_off is not None:
        body["pwmOff"] = pwm_off
    return _with_timestamp(_post(f"/api/devices/{device_id}/waterheater", body))


@server.tool()
def send_tv_command(device_id: str, command: str) -> dict:
    """Sends a remote-control button press to the TV, e.g. VolumeUp,
    VolumeDown, Mute, Home, Return, Exit, Up, Down, Left, Right, Confirm.
    """
    return _with_timestamp(_post(f"/api/devices/{device_id}/command", {"command": command}))


@server.tool()
def send_command(device_id: str, command: str) -> dict:
    """Sends a remote command to any device. Check that device availableCommands
    field in list_devices() first - e.g. denon_ceol supports PowerOn, PowerOff,
    Mute, Unmute, Input:NET, VolumeUp, VolumeDown, Next, Previous. Unknown
    commands are rejected by the device driver with an error.
    """
    return _with_timestamp(_post(f"/api/devices/{device_id}/command", {"command": command}))


@server.tool()
def change_tv_channel(device_id: str, uri: str) -> dict:
    """Changes the TV channel by URI, taken from that TV's "channels" list
    in list_devices().
    """
    return _with_timestamp(_post(f"/api/devices/{device_id}/channel", {"uri": uri}))


@server.tool()
def get_energy_profile(device_id: str, metric: str = "totalEnergyKwh", days_back: int = 8) -> dict:
    """Gets hourly today/yesterday/average energy usage plus today/month
    cost and previous-month comparison for a device (mainly the power
    meter). fetchedAt is when this snapshot was computed - "today"/"month"
    figures are relative to that moment, not necessarily right now.
    """
    return _with_timestamp(_get(
        f"/api/devices/{device_id}/energy-profile",
        params={"metric": metric, "daysBack": days_back},
    ))


@server.tool()
def get_device_history(device_id: str, since_seconds: int = 86400, metric: str | None = None) -> dict:
    """Gets raw time-series history for a device (all sampled metrics, or
    just one if `metric` is given). Each sample already has its own epoch
    "t" timestamp; fetchedAt is just when this query was run (i.e. the
    end of the time window, roughly).

    DO NOT use this for a "what is X right now" question - use
    list_devices() for that instead, it's already live and much cheaper.
    This is for history/trends only. Prefer passing `metric` and a
    smaller `since_seconds` - the default (24h, every sampled metric) can
    be thousands of points; results are capped to the most recent
    MAX_HISTORY_POINTS per series and flagged "truncated" if so, which
    will hide most of a day's data if you don't narrow the request.
    """
    params = {"since": since_seconds}
    if metric:
        params["metric"] = metric
    return _with_capped_history(_with_timestamp(_get(f"/api/devices/{device_id}/history", params=params)))


@server.tool()
def get_climate_history(since_seconds: int = 86400) -> dict:
    """Gets the combined climate overview: indoor temp per room, bathroom
    (ventilation) temp, outdoor temp, and AC compressor load, over time.
    Each sample already has its own epoch "t" timestamp.

    DO NOT use this for "what is the current temperature" - use
    list_devices() instead. This is for trends only, and the default 24h
    window is capped to the most recent MAX_HISTORY_POINTS per series
    (flagged "truncated" if so) - lower since_seconds if you need finer
    detail over a shorter window.
    """
    return _with_capped_history(_with_timestamp(_get("/api/climate/history", params={"since": since_seconds})))


@server.tool()
def get_waterheater_usage() -> dict:
    """Gets the water heater's own 7-day rolling on-time/kWh usage
    history, as reported by the controller itself. "daysAgo: 0" is today
    relative to fetchedAt, not necessarily relative to right now.
    """
    return _with_timestamp(_get("/api/devices/water_heater/waterheater/usage"))


@server.tool()
def relocate_device(device_id: str) -> dict:
    """Forces an immediate MAC-based network re-scan to find a device that
    may have moved to a new IP (DHCP). Only works for devices with a MAC
    configured.
    """
    return _with_timestamp(_post(f"/api/devices/{device_id}/relocate"))


@server.tool()
def scan_network(force: bool = False) -> dict:
    """Scans the local network subnet for hosts and cross-references them
    against known device MAC addresses.
    """
    return _with_timestamp(_get("/api/network/scan", params={"force": str(force).lower()}))


@server.tool()
def get_service_logs(lines: int = 200) -> dict:
    """Tails the home-control service's systemd journal — the app's print()
    output and tracebacks, oldest line first. Use this to debug why a device
    command or automation misbehaved: the drivers print [device_id] lines
    for the commands they send. lines: 1-2000 (default 200).
    """
    return _with_timestamp(_get("/api/logs", params={"lines": min(max(int(lines), 1), 2000)}))


@server.tool()
def deploy(branch: str = "main", restart: bool = True) -> dict:
    """Deploys a branch from GitHub to the Pi: git fetch + checkout -B
    <branch> origin/<branch>, then (unless restart=False) a service restart
    ~1 s later, so the response lands before the process goes down.
    branch: 'main' (release) or 'develop' (test build). Returns the new
    short HEAD. After restart=True the service needs ~10-20 s to come back
    (device warm-up); poll list_devices() until it answers again.
    """
    if branch not in ("main", "develop"):
        raise ValueError("branch must be 'main' or 'develop'")
    return _with_timestamp(_post("/api/deploy", {"branch": branch, "restart": restart}))


if __name__ == "__main__":
    server.run()
