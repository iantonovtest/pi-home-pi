"""Current weather for the home location (Open-Meteo, no API key).

The climate chart's "outdoor" line is the Daikin AC's own outdoor sensor;
this is the actual forecast weather for the house. Snapshots are cached
in memory for WEATHER_CACHE_S so the dashboard's 5 s card-rebuild cycle
costs one cheap local round-trip, not an upstream call every time.
"""

import json
import time
import urllib.request

WEATHER_CACHE_S = 600  # re-fetch upstream at most every 10 minutes

# Home location: Varna, Bulgaria. Override with
# "weather": {"lat": ..., "lon": ..., "name": ...} in config.json.
DEFAULT_LOCATION = {"lat": 43.2141, "lon": 27.9147, "name": "Varna"}

_CURRENT_FIELDS = (
    "temperature_2m",
    "apparent_temperature",
    "relative_humidity_2m",
    "precipitation",
    "weather_code",
    "wind_speed_10m",
    "wind_direction_10m",
)

# (fetched_at_epoch, payload)
_cache = None


def _location():
    try:
        with open("config.json") as f:
            loc = json.load(f).get("weather")
        if loc and loc.get("lat") is not None:
            return loc
    except (OSError, ValueError):
        pass
    return dict(DEFAULT_LOCATION)


def _fetch():
    loc = _location()
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={loc['lat']}&longitude={loc['lon']}"
        "&current=" + ",".join(_CURRENT_FIELDS)
        + "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        + "&timezone=auto&forecast_days=1"
    )
    with urllib.request.urlopen(url, timeout=8) as resp:
        data = json.load(resp)
    return {
        "ok": True,
        "stale": False,
        "location": loc.get("name", ""),
        "updated": int(time.time()),
        "time": data["current"].get("time"),
        "current": {k: data["current"].get(k) for k in _CURRENT_FIELDS},
        "daily": data.get("daily", {}),
    }


def get_weather():
    """Cached weather snapshot for the home location.

    Falls back to the last good snapshot (flagged stale=True) when
    Open-Meteo is unreachable, so the card degrades gracefully instead of
    vanishing during an internet blip.
    """
    global _cache
    now = time.time()
    if _cache and now - _cache[0] < WEATHER_CACHE_S:
        return _cache[1]
    try:
        payload = _fetch()
    except Exception:
        if _cache:
            payload = dict(_cache[1])
            payload["stale"] = True
            return payload
        return {"ok": False, "error": "weather fetch failed"}
    _cache = (now, payload)
    return payload
