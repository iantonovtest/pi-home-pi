"""Home control web server.

Serves a web page listing all devices with on/off toggles, and a small
JSON API. Automations run in the background via APScheduler.
"""

import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import wraps

from flask import Flask, Response, jsonify, render_template, request
from apscheduler.schedulers.background import BackgroundScheduler

from devices import load_devices
from devices.air_purifier_device import AirPurifierUnavailable
from devices.daikin_device import DaikinDevice
from devices.ventilation_device import VentilationDevice
from automations import register_all
from agent.orchestrator import run_agent
import network_scan
import store
import system_stats
import water_heater_weekly
import weather
from ml import train_water_heater
import device_activity

app = Flask(__name__)

store.init_db()

devices = load_devices("config.json")


@app.after_request
def no_cache_static(resp):
    # Personal dev dashboard: never let the browser serve stale JS/CSS after a
    # deploy. No Cache-Control was ever sent on /static/, so browsers
    # heuristic-cache the modules and keep rendering the old chart until a
    # hard refresh. no-store makes every page load fetch the latest files.
    if request.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-store, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp

# Fetching every device's status() is mostly blocking network I/O (HTTP/miIO
# calls to devices on the LAN), and some devices make several sequential
# requests internally (e.g. the Daikin units, the TV). Querying them all in
# parallel instead of one-by-one cuts /api/devices latency from "sum of all
# devices' response times" down to roughly "the slowest single device".
_status_pool = ThreadPoolExecutor(max_workers=max(4, len(devices)))

# Stale-while-revalidate cache for /api/devices. A single slow or flapping
# device (e.g. the ventilation controller while it's down) used to hold the
# ENTIRE response hostage, because _fetch_all_statuses waits for every device
# in parallel. We now serve the last-known snapshot instantly and refresh it
# in the background on a short TTL: the dashboard is always fast, and the
# data is fresh to ~_REFRESH_TTL seconds (it was effectively that stale
# already, since each live poll took 1.5-9 s just to fetch).
_status_cache = []
_cache_ts = 0.0
_refresh_lock = threading.Lock()
_refresh_inflight = False
_REFRESH_TTL = 5.0


def _warm_up_devices():
    """Some device libraries (notably python-miio, used by the vacuum and
    air purifier) pay a one-time "cold start" cost (several seconds) on the
    very first command sent to a freshly-created connection object, then
    respond in milliseconds on every call after that for the lifetime of
    the process. Without this, whoever happens to load the dashboard first
    after a restart eats that delay; doing it once here at startup (in the
    background, so it doesn't delay Flask coming up) means nobody has to.
    """
    for device_id, device in devices.items():
        try:
            device.status()
        except Exception as exc:
            print(f"[warmup] {device_id} failed: {exc}")
    # Prime the status cache so the first dashboard load after a restart
    # returns instantly (last-known data) instead of blocking on a live fetch.
    try:
        with _refresh_lock:
            _status_cache[:] = _fetch_all_statuses()
            _cache_ts = time.time()
    except Exception as exc:
        print(f"[warmup] cache prime failed: {exc}")


threading.Thread(target=_warm_up_devices, daemon=True).start()


def _fetch_all_statuses():
    futures = {device_id: _status_pool.submit(device.status) for device_id, device in devices.items()}
    results = []
    for device_id, future in futures.items():
        try:
            results.append(future.result(timeout=20))
        except Exception as exc:
            print(f"[api_devices] {device_id} status() failed: {exc}")
            results.append({"id": device_id, "name": devices[device_id].name, "on": False, "online": False})
    return results


def _background_refresh():
    global _refresh_inflight
    try:
        fresh = _fetch_all_statuses()
        with _refresh_lock:
            now = time.time()
            old_by_id = {e.get("id"): e for e in _status_cache}
            merged = []
            for entry in fresh:
                did = entry.get("id")
                ts = _publish_ts.get(did)
                if ts is not None and now - ts < _PUBLISH_PROTECT_S and did in old_by_id:
                    # Keep the verified post-mutation entry (see
                    # _PUBLISH_PROTECT_S); the contradicting fresh read is the
                    # controller's transient post-set race.
                    merged.append(old_by_id[did])
                else:
                    merged.append(entry)
            _status_cache[:] = merged
            _cache_ts = time.time()
    except Exception as exc:
        print(f"[refresh] failed: {exc}")
    finally:
        _refresh_inflight = False


def _maybe_refresh():
    global _refresh_inflight
    with _refresh_lock:
        if time.time() - _cache_ts < _REFRESH_TTL or _refresh_inflight:
            return
        _refresh_inflight = True
    threading.Thread(target=_background_refresh, daemon=True).start()


def _publish_status(device_id, status):
    """Publish a device's fresh status into the /api/devices cache right
    after a successful mutation. The cache normally only refreshes on a short
    TTL in the background; without this, the next dashboard poll would serve
    the stale pre-mutation snapshot and the UI would repaint the old value
    over the change the user just made (the value "jumps back" until the next
    background refresh lands)."""
    if status is None:
        return
    with _refresh_lock:
        for i, entry in enumerate(_status_cache):
            if entry.get("id") == device_id:
                _status_cache[i] = status
                break
        else:
            # Device missing from the cache (e.g. it was down during the last
            # refresh): append it so the next GET includes it at all.
            _status_cache.append(status)
        # Stamp the protection window on BOTH paths (a `return` here would
        # skip it and silently disable the stale-refresh guard).
        _publish_ts[device_id] = time.time()


# Per-device mutation lock: some controllers (notably the water heater's
# ESP8266) cannot absorb overlapping set commands — a rapid double press
# issued two sets ~200 ms apart and the controller reset for several seconds
# (card showed "--"). Serializing the mutation window (apply + status read)
# per device keeps the second press waiting ~0.3-0.5 s instead of piling onto
# the first request.
_mutation_locks = {}
_mutation_locks_guard = threading.Lock()

# device_id -> time of the last mutation-published status. A background
# refresh must not overwrite a recently verified post-mutation entry with a
# contradictory read: the water heater's ESP8266 can report the PRE-set value
# from /api/status for a few seconds after a set lands (observed: response
# said 44, a status read ~5 s later said 45, then 44 again). The published
# value was read from the device right after the mutation, so it is the
# trusted one; the contradicting refresh read is treated as transient and the
# next cycle picks up the settled value.
_publish_ts = {}
_PUBLISH_PROTECT_S = 10.0


def _device_mutation_lock(device_id):
    with _mutation_locks_guard:
        lock = _mutation_locks.get(device_id)
        if lock is None:
            lock = threading.Lock()
            _mutation_locks[device_id] = lock
        return lock


def _sample_all_devices():
    """Background job: snapshot every device's metrics into the database."""
    for device_id, device in devices.items():
        try:
            status = device.status()
            # Poll results feed the DSI display's activity log; without this
            # the log only shows manual commands and sits empty between them.
            device_activity.record(
                device_id, "poll",
                "on" if status.get("on") else "off", ok=True,
            )
            # The AC units are a multi-split system sharing one outdoor
            # compressor, so every indoor unit reports the *same* compressor
            # frequency. Only persist it from the one designated unit
            # (config: "primary_compressor_sensor": true) so we don't store
            # 3x duplicate rows for a single physical value.
            if status.get("cardType") == "aircon" and (
                "compressorFreq" in status or "todayEnergyKwhEstimate" in status
            ):
                # same single outdoor unit also means the energy estimate is
                # a shared system value, not per-room - store it once too.
                if not device.config.get("primary_compressor_sensor"):
                    status = dict(status)
                    status.pop("compressorFreq", None)
                    status.pop("todayEnergyKwhEstimate", None)
            store.record_status(device_id, status)
        except Exception as exc:  # never let one device break the sampler
            device_activity.record(
                device_id, "poll", "", ok=False, error=type(exc).__name__
            )
            print(f"[sampler] {device_id} failed: {exc}")


scheduler = BackgroundScheduler()
register_all(scheduler, devices)
scheduler.add_job(_sample_all_devices, "interval", seconds=60, id="sampler")
scheduler.add_job(store.prune, "interval", hours=24, id="prune")
scheduler.start()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/dashboard")
def api_dashboard():
    """A compact endpoint for the DSI display; no device polling is triggered."""
    return jsonify(system_stats.get_metrics())


@app.route("/api/device-activity")
def api_device_activity():
    """Recent device calls. Pass ``since`` (epoch seconds) for incremental fetches."""
    try:
        since = float(request.args.get("since") or 0)
    except ValueError:
        since = 0
    return jsonify({"entries": device_activity.entries(since, limit=120)})


@app.route("/agent")
def agent_page():
    return render_template("agent.html")


@app.route("/display")
def display_page():
    return render_template("display.html")


@app.route("/api/agent/chat", methods=["POST"])
def api_agent_chat():
    body = request.get_json(silent=True) or {}
    messages = body.get("messages")
    think = bool(body.get("think", False))
    if not isinstance(messages, list) or not messages:
        return jsonify({"error": "messages (non-empty list) required"}), 400
    try:
        result = run_agent(messages, think=think)
    except Exception as exc:  # noqa: BLE001 - surface any agent-loop failure to the UI
        import traceback
        traceback.print_exc()
        error_text = str(exc)
        # ExceptionGroup (from the agent's asyncio TaskGroup) hides the
        # real cause behind a generic summary - unwrap it for a useful
        # error message instead of just "unhandled errors in a TaskGroup".
        for sub in getattr(exc, "exceptions", []) or []:
            error_text = f"{error_text}: {sub!r}"
        return jsonify({"error": error_text}), 500
    return jsonify(result)


@app.route("/api/devices")
def api_devices():
    with _refresh_lock:
        data = list(_status_cache)
        ready = bool(data)
    if not ready:
        # First request before any refresh has completed: fetch synchronously
        # once so the very first load still has data.
        fresh = _fetch_all_statuses()
        with _refresh_lock:
            _status_cache[:] = fresh
            _cache_ts = time.time()
        data = list(fresh)
    _maybe_refresh()
    return jsonify(data)


@app.route("/api/devices/<device_id>/history")
def api_device_history(device_id):
    if device_id not in devices:
        return jsonify({"error": "unknown device"}), 404
    since = int(request.args.get("since", 86400))
    metric = request.args.get("metric")
    if metric:
        return jsonify({"metric": metric, "series": store.get_series(device_id, metric, since)})
    return jsonify({"series": store.get_device_series(device_id, since)})


@app.route("/api/devices/<device_id>/energy-profile")
def api_energy_profile(device_id):
    if device_id not in devices:
        return jsonify({"error": "unknown device"}), 404
    metric = request.args.get("metric", "totalEnergyKwh")
    days_back = int(request.args.get("daysBack", 8))
    return jsonify(store.get_hourly_energy_profile(device_id, metric, days_back))


@app.route("/api/climate/history")
def api_climate_history():
    """Combined indoor (per aircon room) / bathroom / outdoor temperature
    history, for the climate overview chart. Aggregating server-side keeps
    this to one request instead of one per room.
    """
    since = int(request.args.get("since", 86400))

    rooms = []
    outdoor_series = []
    compressor = None
    for device_id, device in devices.items():
        if not isinstance(device, DaikinDevice):
            continue
        rooms.append({
            "id": device_id,
            "name": device.name,
            "series": store.get_series(device_id, "indoorTempC", since),
            # change-only step series: the AC target setpoint, for the dashed
            # per-room target line on the climate chart (see climate.js)
            "target": store.get_series(device_id, "targetTemp", since),
        })
        if not outdoor_series:
            candidate = store.get_series(device_id, "outdoorTempC", since)
            if candidate:
                outdoor_series = candidate
        # The AC units share one outdoor compressor, so only the
        # designated unit's compressorFreq reflects real load (see the
        # same primary_compressor_sensor gating in the sampler).
        if device.config.get("primary_compressor_sensor"):
            compressor = {
                "id": device_id,
                "name": device.name,
                "series": store.get_series(device_id, "compressorFreq", since),
            }

    bathroom = None
    for device_id, device in devices.items():
        if isinstance(device, VentilationDevice):
            # Prefer the device's own on-board history buffer (24h at 60s
            # resolution) over our sampler's series, since the sampler only
            # started recording temperatureC recently and the device's
            # buffer already has a full day.
            series = device.get_temp_history() if hasattr(device, "get_temp_history") else []
            if not series:
                series = store.get_series(device_id, "temperatureC", since)
            bathroom = {
                "id": device_id,
                "name": device.name,
                "series": series,
            }
            break

    return jsonify({
        "rooms": rooms,
        "bathroom": bathroom,
        "outdoor": outdoor_series,
        "compressor": compressor,
    })


@app.route("/api/weather")
def api_weather():
    """Current weather + today's forecast for the home location.

    Served from a 10-minute in-memory cache (see weather.py) so the
    dashboard's 5 s card rebuild never hits the upstream API directly.
    """
    data = weather.get_weather()
    if not data.get("ok"):
        return jsonify(data), 502
    return jsonify(data)


@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    return jsonify(store.all_settings())


@app.route("/api/settings", methods=["POST"])
def api_set_settings():
    body = request.get_json(silent=True) or {}
    for key, value in body.items():
        store.set_setting(key, value)
    return jsonify(store.all_settings())


@app.route("/api/network/scan", methods=["GET"])
def api_network_scan():
    """Scans the local subnet (ping sweep + ARP table) and cross-references
    hosts against configured devices' MAC addresses, so you can see what's
    on the network and which IP each known device currently has — useful
    since we can't rely on static DHCP reservations here.
    """
    force = request.args.get("force", "false").lower() == "true"
    hosts = network_scan.scan_subnet(force=force)

    mac_to_device = {}
    for device_id, device in devices.items():
        if getattr(device, "mac", None):
            mac_to_device[network_scan.normalize_mac(device.mac)] = {
                "id": device_id,
                "name": device.name,
            }

    results = []
    for host in hosts:
        normalized = network_scan.normalize_mac(host["mac"])
        match = mac_to_device.get(normalized)
        results.append({
            "ip": host["ip"],
            "mac": host["mac"],
            "knownDevice": match,
        })
    results.sort(key=lambda h: tuple(int(p) for p in h["ip"].split(".")))
    return jsonify({"hosts": results})


@app.route("/api/devices/<device_id>/relocate", methods=["POST"])
def api_device_relocate(device_id):
    """Forces an immediate MAC-based re-resolve for a device, bypassing the
    normal cooldown — for a manual "try to find it now" button.
    """
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not getattr(device, "mac", None):
        return jsonify({"error": "device has no MAC configured, can't auto-locate"}), 400

    current_ip = getattr(device, "_ip", None) or device.current_ip()
    found_ip = network_scan.find_ip_by_mac(device.mac, force=True)
    if not found_ip:
        return jsonify({"found": False, "message": "device not found on the network by its MAC address"})

    if found_ip != current_ip:
        device.apply_resolved_ip(found_ip)
        store.set_setting(device._stored_ip_key(), found_ip)
        return jsonify({"found": True, "ip": found_ip, "changed": True})
    return jsonify({"found": True, "ip": found_ip, "changed": False})


@app.route("/api/devices/<device_id>/toggle", methods=["POST"])
def api_toggle(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    with _device_mutation_lock(device_id):
        device.toggle()
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/on", methods=["POST"])
def api_on(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    with _device_mutation_lock(device_id):
        device.turn_on()
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/off", methods=["POST"])
def api_off(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    with _device_mutation_lock(device_id):
        device.turn_off()
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/mode", methods=["POST"])
def api_mode(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not device.supports_mode:
        return jsonify({"error": "device does not support mode switching"}), 400

    body = request.get_json(silent=True) or {}
    mode = body.get("mode")
    if mode not in ("auto", "manual"):
        return jsonify({"error": "mode must be 'auto' or 'manual'"}), 400

    with _device_mutation_lock(device_id):
        device.set_mode(mode, speed_high=body.get("speedHigh"), fan_on=body.get("fanOn"))
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/aircon", methods=["POST"])
def api_aircon(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not getattr(device, "is_aircon", False):
        return jsonify({"error": "device does not support aircon controls"}), 400

    body = request.get_json(silent=True) or {}
    with _device_mutation_lock(device_id):
        device.apply(
            pow=body.get("pow"),
            mode=body.get("mode"),
            temp=body.get("temp"),
            fan_rate=body.get("fanRate"),
            fan_dir=body.get("fanDir"),
        )
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/command", methods=["POST"])
def api_command(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not device.is_remote:
        return jsonify({"error": "device does not support remote commands"}), 400

    body = request.get_json(silent=True) or {}
    command = body.get("command")
    if not command:
        return jsonify({"error": "missing 'command'"}), 400

    with _device_mutation_lock(device_id):
        try:
            device.send_command(command)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/open_app", methods=["POST"])
def api_open_app(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "open_app"):
        return jsonify({"error": "device does not support opening apps"}), 400

    body = request.get_json(silent=True) or {}
    uri = body.get("uri")
    if not uri:
        return jsonify({"error": "missing 'uri'"}), 400

    with _device_mutation_lock(device_id):
        device.open_app(uri)
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/apps", methods=["GET"])
def api_apps(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "get_app_list"):
        return jsonify({"error": "device does not support listing apps"}), 400

    return jsonify(device.get_app_list())


@app.route("/api/devices/<device_id>/channel", methods=["POST"])
def api_channel(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "change_channel"):
        return jsonify({"error": "device does not support channel switching"}), 400

    body = request.get_json(silent=True) or {}
    uri = body.get("uri")
    if not uri:
        return jsonify({"error": "missing 'uri'"}), 400

    with _device_mutation_lock(device_id):
        device.change_channel(uri)
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/heos", methods=["POST"])
def api_heos(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if getattr(device, "card_type", None) != "heos":
        return jsonify({"error": "device is not a HEOS player"}), 400

    body = request.get_json(silent=True) or {}
    with _device_mutation_lock(device_id):
        if "level" in body:
            device.set_volume(body["level"])
        else:
            return jsonify({"error": "missing 'level'"}), 400
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/epg/start", methods=["POST"])
def api_epg_start(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "start_epg_scan"):
        return jsonify({"error": "device does not support EPG scanning"}), 400

    device.start_epg_scan()
    return jsonify(device.get_epg_state())


@app.route("/api/devices/<device_id>/epg", methods=["GET"])
def api_epg_state(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "get_epg_state"):
        return jsonify({"error": "device does not support EPG scanning"}), 400

    return jsonify(device.get_epg_state())


@app.route("/api/devices/<device_id>/epg/cancel", methods=["POST"])
def api_epg_cancel(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "cancel_epg_scan"):
        return jsonify({"error": "device does not support EPG scanning"}), 400

    device.cancel_epg_scan()
    return jsonify(device.get_epg_state())


@app.route("/api/devices/<device_id>/purifier", methods=["POST"])
def api_purifier(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "apply") or device.card_type != "airpurifier":
        return jsonify({"error": "device does not support air purifier controls"}), 400

    body = request.get_json(silent=True) or {}
    with _device_mutation_lock(device_id):
        try:
            device.apply(
                pow=body.get("pow"),
                mode=body.get("mode"),
                favorite_level=body.get("favoriteLevel"),
                led=body.get("led"),
                buzzer=body.get("buzzer"),
                child_lock=body.get("childLock"),
            )
        except AirPurifierUnavailable as exc:
            return jsonify({"error": str(exc)}), 502
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/vacuum", methods=["POST"])
def api_vacuum(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "apply") or device.card_type != "vacuum":
        return jsonify({"error": "device does not support vacuum controls"}), 400

    body = request.get_json(silent=True) or {}
    with _device_mutation_lock(device_id):
        try:
            device.apply(
                action=body.get("action"),
                fan_speed=body.get("fanSpeed"),
                child_lock=body.get("childLock"),
                rooms=body.get("rooms"),
                zones=body.get("zones"),
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/waterheater", methods=["POST"])
def api_waterheater(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if getattr(device, "card_type", None) != "waterheater":
        return jsonify({"error": "device does not support water heater controls"}), 400

    body = request.get_json(silent=True) or {}
    with _device_mutation_lock(device_id):
        try:
            device.apply(
                enabled=body.get("enabled"),
                setpoint=body.get("setpoint"),
                hysteresis=body.get("hysteresis"),
                use_schedule=body.get("useSchedule"),
                pwm=body.get("pwm"),
                pwm_on=body.get("pwmOn"),
                pwm_off=body.get("pwmOff"),
            )
        except (ValueError, TypeError) as exc:
            return jsonify({"error": str(exc)}), 400
        status = device.status()
    _publish_status(device_id, status)
    return jsonify(status)


@app.route("/api/devices/<device_id>/waterheater/history", methods=["GET"])
def api_waterheater_history(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "get_history"):
        return jsonify({"error": "no history"}), 400
    # get_history() returns {"history": [...], "onRuns": [[start, end], ...], "days": N}.
    resp = jsonify(device.get_history())
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/devices/<device_id>/waterheater/usage", methods=["GET"])
def api_waterheater_usage(device_id):
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if not hasattr(device, "get_usage_history"):
        return jsonify({"error": "no usage history"}), 400
    return jsonify({"history": device.get_usage_history()})


@app.route("/api/devices/<device_id>/waterheater/weekly", methods=["GET"])
def api_waterheater_weekly(device_id):
    """Learned weekly hot-water usage plus the generated per-weekday
    schedule from water_heater_weekly. Read-only; 30-min server-side cache.

    ?basis=temp (default) — draw sessions from tank tempC drops
    (grid = ΔT per occurrence, boost offset from learned reheat rate);
    ?basis=element — heaterOn on-minutes per occurrence;
    ?basis=nn — learned pure-Python NN (grid = draw probability)."""
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if getattr(device, "card_type", None) != "waterheater":
        return jsonify({"error": "not a water heater"}), 400
    basis = request.args.get("basis", "temp")
    if basis not in ("temp", "element", "nn"):
        return jsonify({"error": "basis must be 'temp', 'element' or 'nn'"}), 400
    try:
        status = device.status()
    except Exception:
        status = {}
    slots = [s for s in (status.get("schedule") or []) if s.get("enabled")]
    resp = jsonify(water_heater_weekly.weekly_profile(device_id, slots, basis))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/devices/<device_id>/waterheater/weekly/apply", methods=["POST"])
def api_waterheater_weekly_apply(device_id):
    """Push one weekday's learned slots to the controller and enable
    schedule mode. Body: {dow: 0-6 (0=Monday; omitted = today),
    basis: "temp"|"element"|"nn"} (default "temp")."""
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if getattr(device, "card_type", None) != "waterheater":
        return jsonify({"error": "not a water heater"}), 400
    body = request.get_json(silent=True) or {}
    dow = body.get("dow")
    try:
        info = water_heater_weekly.apply_weekday(
            device, device_id,
            datetime.now().weekday() if dow is None else dow,
            body.get("basis", "temp"), source="manual")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"error": f"push failed: {exc}"}), 502
    status = device.status()
    _publish_status(device_id, status)
    return jsonify({"applied": info, "status": status})


@app.route("/api/devices/<device_id>/waterheater/weekly/apply", methods=["GET"])
def api_waterheater_weekly_apply_status(device_id):
    """Last applied push (persisted in water_heater_last_push.json)."""
    return jsonify({"lastPush": water_heater_weekly.load_last_push()})


@app.route("/api/devices/<device_id>/waterheater/retrain", methods=["GET"])
def api_waterheater_retrain_status(device_id):
    """NN retrain status + the current model's training info."""
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if getattr(device, "card_type", None) != "waterheater":
        return jsonify({"error": "not a water heater"}), 400
    resp = jsonify(train_water_heater.retrain_status())
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/devices/<device_id>/waterheater/retrain", methods=["POST"])
def api_waterheater_retrain(device_id):
    """Start an NN retrain in the background (~10-25 min on the Pi 3). It
    only rewrites ml/water_heater_nn.json — never pushes to the ESP."""
    device = devices.get(device_id)
    if device is None:
        return jsonify({"error": "unknown device"}), 404
    if getattr(device, "card_type", None) != "waterheater":
        return jsonify({"error": "not a water heater"}), 400
    started, status = train_water_heater.start_retrain(source="button")
    if not started:
        return jsonify({"error": "retrain already running",
                        "status": status}), 409
    resp = jsonify({"started": True, "status": status})
    resp.headers["Cache-Control"] = "no-store"
    return resp, 202


def _get_vacuum(device_id):
    device = devices.get(device_id)
    if device is None:
        return None, (jsonify({"error": "unknown device"}), 404)
    if getattr(device, "card_type", None) != "vacuum" or not getattr(device, "map_supported", False):
        return None, (jsonify({"error": "device does not support map"}), 400)
    return device, None


@app.route("/api/devices/<device_id>/map/login/start", methods=["POST"])
def api_map_login_start(device_id):
    device, err = _get_vacuum(device_id)
    if err:
        return err
    img = device.start_map_login()
    if img is None:
        return jsonify({"error": "failed to start QR login"}), 502
    import base64
    return jsonify({"qr": "data:image/jpeg;base64," + base64.b64encode(img).decode()})


@app.route("/api/devices/<device_id>/map/login/poll", methods=["POST"])
def api_map_login_poll(device_id):
    device, err = _get_vacuum(device_id)
    if err:
        return err
    result = device.poll_map_login()
    return jsonify({"loggedIn": result is True, "waiting": result is False, "error": result is None})


@app.route("/api/devices/<device_id>/map/logout", methods=["POST"])
def api_map_logout(device_id):
    device, err = _get_vacuum(device_id)
    if err:
        return err
    device.logout_map()
    return jsonify({"loggedIn": False})


@app.route("/api/devices/<device_id>/map.png", methods=["GET"])
def api_map_image(device_id):
    device, err = _get_vacuum(device_id)
    if err:
        return err
    img = device.get_map_image()
    if img is None:
        return jsonify({"error": "map unavailable (not logged in or no map yet)"}), 404
    return Response(img, mimetype="image/png")


@app.route("/api/devices/<device_id>/map/calibration", methods=["GET"])
def api_map_calibration(device_id):
    device, err = _get_vacuum(device_id)
    if err:
        return err
    calibration = device.get_map_calibration()
    if calibration is None:
        return jsonify({"error": "calibration unavailable"}), 404
    return jsonify({"calibration": calibration})


# --- Service ops endpoints: logs + deploy ----------------------------------
#
# The ops loop (check logs, deploy from GitHub, restart) used to mean SSH
# into the Pi from a workstation. These two endpoints expose the same
# operations over the API so the dashboard, the agent, and any other client
# can do it without shell access. The unit name and allowed branches are
# hard-coded on purpose: this is a LAN-only ops tool, and the endpoints
# should do exactly one documented thing, nothing more.

_OPS_UNIT = "home-control"
_DEPLOY_ALLOWED_BRANCHES = ("main", "develop")
_REPO_DIR = os.path.dirname(os.path.abspath(__file__))


def _git(args, timeout=60):
    """Runs a git command in the repo dir; returns (rc, stdout, stderr)."""
    result = subprocess.run(
        ["git"] + args, cwd=_REPO_DIR, capture_output=True, text=True, timeout=timeout
    )
    return result.returncode, (result.stdout or "").strip(), (result.stderr or "").strip()


@app.route("/api/logs", methods=["GET"])
def api_logs():
    """Tails the home-control service's systemd journal — the app's print()
    output, tracebacks, and scheduler output all land there (stdout goes to
    the journal). `lines` (default 200, max 2000) is how many journal lines
    to return, oldest first. Use this to debug why a device command or
    automation misbehaved: the drivers print [device_id] lines for the
    commands they send.
    """
    try:
        lines = min(max(int(request.args.get("lines", 200)), 1), 2000)
    except ValueError:
        return jsonify({"error": "lines must be an integer"}), 400
    try:
        result = subprocess.run(
            ["sudo", "-n", "journalctl", "-u", _OPS_UNIT, "--no-pager", "-n", str(lines)],
            capture_output=True, text=True, timeout=30,
        )
    except Exception as exc:  # noqa: BLE001 - surface the failure verbatim
        return jsonify({"error": f"journalctl failed: {exc}"}), 500
    if result.returncode != 0:
        return jsonify({"error": (result.stderr or "journalctl failed").strip()}), 500
    log_lines = result.stdout.splitlines()
    return jsonify({"unit": _OPS_UNIT, "count": len(log_lines), "lines": log_lines})


@app.route("/api/deploy", methods=["GET"])
def api_deploy_status():
    """Current deployed state: which branch is checked out on the Pi, the
    short HEAD, the upstream it tracks, and whether the working tree is
    dirty. Read-only counterpart to POST /api/deploy."""
    rc, head, err = _git(["rev-parse", "HEAD"])
    if rc != 0:
        return jsonify({"error": f"git rev-parse failed: {err}"}), 500
    rc, short, err = _git(["rev-parse", "--short", "HEAD"])
    rc, branch, _ = _git(["branch", "--show-current"])
    rc, dirty, _ = _git(["status", "--porcelain"])
    return jsonify({
        "head": head[:12],
        "headShort": short,
        "branch": branch or None,
        "dirty": bool(dirty),
    })


@app.route("/api/deploy", methods=["POST"])
def api_deploy():
    """Pulls a branch from GitHub and checks it out on the Pi (resetting the
    local branch to origin/<branch> — the 'Pi only pulls' side of the
    PC-push workflow), optionally scheduling a service restart afterwards.
    Body: {"branch": "main"|"develop", "restart": true|false}. The branch is
    allow-listed and the checkout always resets to the remote branch, so the
    endpoint cannot run arbitrary commands.
    """
    body = request.get_json(silent=True) or {}
    branch = body.get("branch")
    if branch not in _DEPLOY_ALLOWED_BRANCHES:
        return jsonify({"error": f"branch must be one of {list(_DEPLOY_ALLOWED_BRANCHES)}"}), 400
    restart = bool(body.get("restart", True))

    rc, _, err = _git(["fetch", "origin"])
    if rc != 0:
        return jsonify({"ok": False, "error": f"git fetch failed: {err}"}), 500
    rc, _, err = _git(["checkout", "-B", branch, f"origin/{branch}"])
    if rc != 0:
        return jsonify({"ok": False, "error": f"git checkout failed: {err}"}), 500
    rc, short, _ = _git(["rev-parse", "--short", "HEAD"])

    restart_state = "none"
    if restart:
        # The restart must happen AFTER this response is sent: restarting
        # the service from inside the request would kill the process before
        # the client gets an answer. A detached subshell (new session,
        # re-parented to init) with a short sleep survives the response and
        # does the restart.
        subprocess.Popen(
            ["sh", "-c", "sleep 1; sudo -n systemctl restart " + _OPS_UNIT],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        restart_state = "scheduled"
    return jsonify({"ok": True, "branch": branch, "head": short, "restart": restart_state})


if __name__ == "__main__":
    # host="0.0.0.0" so it's reachable from other devices on the LAN
    # threaded=True so a slow/unresponsive device (e.g. a Wi-Fi hiccup talking
    # to the air purifier or an AC unit) doesn't block every other request.
    app.run(host="0.0.0.0", port=8080, debug=False, threaded=True)