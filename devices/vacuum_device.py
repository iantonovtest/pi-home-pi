"""Roborock vacuum driver (works over the older miIO "vacuum" protocol, used
by Roborock S5 and similar models), via python-miio.

Config fields (in config.json):
  "ip": "192.168.100.44"
  "token": "<32-char device token>"
  "mac": "40:31:3C:A9:E7:A5"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
Optional (for live map via Xiaomi cloud):
  "country": "de"          (Xiaomi server region the device is registered in)
  "cloud_device_id": "117915424"   (the numeric "did" from token_extractor)
  "user_id": "..."         (optional; not needed for map URL fetch)
"""

import time

from miio import RoborockVacuum
from miio.exceptions import DeviceException

from .base import Device, _log_device_call

try:
    from vacuum_map import XiaomiCloudConnector
    _HAS_MAP = True
except Exception:  # pragma: no cover - missing Pillow/crypto
    _HAS_MAP = False

ACTIONS = {
    "start": "resume_or_start",
    "pause": "pause",
    "stop": "stop",
    "home": "home",
    "spot": "spot",
    "find": "find",
}


def _pct_remaining(used, total):
    """used/total are timedeltas; returns integer percent remaining, 0-100."""
    try:
        remaining = 1 - (used.total_seconds() / total.total_seconds())
        return max(0, min(100, round(remaining * 100)))
    except (AttributeError, ZeroDivisionError):
        return None


class VacuumDevice(Device):
    card_type = "vacuum"

    # How long to wait before retrying get_room_mapping() again after it
    # came back empty (it's a slow miIO call; no point hammering it every
    # 5s poll while the vacuum has no saved map yet).
    ROOMS_RETRY_COOLDOWN = 300

    def __init__(self, device_id, name, ip, token, timeout=5, country=None,
                 cloud_device_id=None, user_id=None, **config):
        super().__init__(device_id, name, ip=ip, **config)
        self._token = token
        self._timeout = timeout
        self._ip = self.load_persisted_ip(ip)
        self._device = RoborockVacuum(self._ip, token)
        self._device.timeout = timeout
        self._fan_presets = None  # cached {name: value}, rarely changes
        self._rooms_cache = []  # cached room mapping
        self._rooms_last_attempt = 0  # cooldown for retrying empty room mapping
        # Cloud map support
        self._country = country
        self._cloud_device_id = cloud_device_id
        self._user_id = user_id
        self._cloud = None
        self._cloud_started = False

    def apply_resolved_ip(self, new_ip):
        self._ip = new_ip
        self._device = RoborockVacuum(new_ip, self._token)
        self._device.timeout = self._timeout

    def _get_cloud(self):
        if not _HAS_MAP:
            return None
        if self._cloud is None:
            self._cloud = XiaomiCloudConnector()
        return self._cloud

    @property
    def map_supported(self):
        return _HAS_MAP and self._country is not None

    def map_login_status(self):
        cloud = self._get_cloud()
        if cloud is None:
            return {"supported": False, "loggedIn": False}
        return {"supported": True, "loggedIn": cloud.is_logged_in()}

    def start_map_login(self):
        """Returns QR image bytes for the Mi Home app to scan, or None."""
        cloud = self._get_cloud()
        if cloud is None:
            return None
        img = cloud.start_qr_login()
        self._cloud_started = img is not None
        return img

    def poll_map_login(self):
        """Polls for QR scan completion. Returns True/False/None."""
        cloud = self._get_cloud()
        if cloud is None or not self._cloud_started:
            return None
        result = cloud.finish_qr_login()
        if result:
            self._cloud_started = False
        return result

    def logout_map(self):
        cloud = self._get_cloud()
        if cloud is not None:
            cloud.logout()

    def get_map_image(self):
        """Returns rendered map PNG bytes, or None if unavailable/not logged in."""
        result = self._get_map_result()
        return result[0] if result else None

    def get_map_calibration(self):
        """Returns calibration points for pixel<->vacuum coord translation."""
        result = self._get_map_result()
        return result[1] if result else None

    def _get_map_result(self):
        cloud = self._get_cloud()
        if cloud is None or not cloud.is_logged_in() or self._country is None:
            return None
        try:
            map_name = self._device.map()[0]
        except (DeviceException, OSError, IndexError):
            return None
        if not map_name or map_name == "retry":
            return None
        try:
            return cloud.get_map_with_calibration(
                self._country, self._user_id, self._cloud_device_id,
                self._device.model if hasattr(self._device, "model") else "roborock.vacuum.s5",
                name=map_name)
        except Exception:
            return None


    def _presets(self):
        if self._fan_presets is None:
            try:
                self._fan_presets = self._device.fan_speed_presets()
            except DeviceException:
                return {}
        return self._fan_presets

    @_log_device_call("turn_on")
    def turn_on(self):
        self._device.resume_or_start()

    @_log_device_call("turn_off")
    def turn_off(self):
        self._device.stop()

    def is_on(self):
        try:
            return self._device.status().is_on
        except DeviceException:
            if self.try_reresolve_ip(self._ip):
                try:
                    return self._device.status().is_on
                except DeviceException:
                    pass
            return False

    @_log_device_call("action")
    def do_action(self, action):
        method_name = ACTIONS.get(action)
        if not method_name:
            raise ValueError(f"unknown vacuum action '{action}'")
        getattr(self._device, method_name)()

    @_log_device_call("fan")
    def set_fan_speed(self, preset_name):
        presets = self._presets()
        if preset_name not in presets:
            raise ValueError(f"unknown fan speed preset '{preset_name}'")
        self._device.set_fan_speed_preset(presets[preset_name])

    @_log_device_call("child_lock")
    def set_child_lock(self, enabled):
        self._device.set_child_lock(bool(enabled))

    def get_rooms(self):
        """Returns [{"id": segment_id, "name": label}] from the vacuum's room
        mapping. The mapping is populated by the Xiaomi cloud once the vacuum
        has a saved map; may be empty when docked/idle with no active map.
        """
        try:
            mapping = self._device.get_room_mapping()
        except (DeviceException, OSError):
            return []
        rooms = []
        if isinstance(mapping, list):
            for entry in mapping:
                # entry is typically [segment_id, "cloud_id"] or just segment_id
                if isinstance(entry, (list, tuple)) and entry:
                    seg = entry[0]
                    rooms.append({"id": seg, "name": f"Room {seg}"})
                elif isinstance(entry, int):
                    rooms.append({"id": entry, "name": f"Room {entry}"})
        return rooms

    @_log_device_call("rooms")
    def clean_rooms(self, segment_ids):
        """Clean the given room segment IDs."""
        if not segment_ids:
            raise ValueError("no rooms specified")
        segments = [int(s) for s in segment_ids]
        self._device.segment_clean(segments)

    @_log_device_call("zones")
    def clean_zones(self, zones):
        """Clean rectangular zones. Each zone: [x1, y1, x2, y2, iterations]
        (coordinates in the vacuum's internal mm grid).
        """
        if not zones:
            raise ValueError("no zones specified")
        self._device.zoned_clean(zones)

    @_log_device_call("spot")
    def spot_clean(self):
        self._device.spot()

    def apply(self, action=None, fan_speed=None, child_lock=None, rooms=None, zones=None):
        if action is not None:
            self.do_action(action)
        if fan_speed is not None:
            self.set_fan_speed(fan_speed)
        if child_lock is not None:
            self.set_child_lock(child_lock)
        if rooms is not None:
            self.clean_rooms(rooms)
        if zones is not None:
            self.clean_zones(zones)

    def status(self):
        """Overridden (like the air purifier) to make a single status
        round-trip per poll instead of several.
        """
        base = {
            "id": self.id,
            "name": self.name,
            "cardType": self.card_type,
            "mac": self.mac,
            "supportsMode": self.supports_mode,
            "mapSupported": self.map_supported,
            "mapLoggedIn": self.map_login_status().get("loggedIn", False) if self.map_supported else False,
        }

        try:
            s = self._device.status()
        except DeviceException:
            if self.try_reresolve_ip(self._ip):
                try:
                    s = self._device.status()
                except DeviceException:
                    base["on"] = False
                    return base
            else:
                base["on"] = False
                return base

        presets = self._presets()
        current_preset = next((name for name, value in presets.items() if value == s.fanspeed), None)

        try:
            consumables = self._device.consumable_status()
        except DeviceException:
            consumables = None

        try:
            history = self._device.clean_history()
        except DeviceException:
            history = None

        base.update(
            {
                "on": s.is_on,
                "state": s.state,
                "battery": s.battery,
                "fanSpeed": s.fanspeed,
                "fanSpeedPreset": current_preset,
                "fanSpeedPresets": list(presets.keys()),
                "cleanTimeSec": int(s.clean_time.total_seconds()) if s.clean_time else None,
                "cleanAreaM2": s.clean_area,
                "errorCode": s.error_code,
                "error": s.error,
                "isPaused": s.is_paused,
                "inZoneCleaning": s.in_zone_cleaning,
                "inSegmentCleaning": s.in_segment_cleaning,
            }
        )

        if consumables:
            base.update(
                {
                    "mainBrushLeftPct": _pct_remaining(consumables.main_brush, consumables.main_brush_total),
                    "sideBrushLeftPct": _pct_remaining(consumables.side_brush, consumables.side_brush_total),
                    "filterLeftPct": _pct_remaining(consumables.filter, consumables.filter_total),
                    "sensorLeftPct": _pct_remaining(consumables.sensor_dirty, consumables.sensor_dirty_total),
                }
            )

        if history:
            base.update(
                {
                    "totalCleanCount": history.count,
                    "totalCleanAreaM2": history.total_area,
                    "totalCleanDurationSec": int(history.total_duration.total_seconds()) if history.total_duration else None,
                }
            )

        base["rooms"] = self._cached_rooms()

        return base

    def _cached_rooms(self):
        """Room mapping changes rarely, and get_room_mapping() is a slow
        miIO call. Cache it and only retry if empty AND the cooldown has
        elapsed — otherwise this would re-fetch on every single poll
        forever whenever the vacuum has no saved map yet (a real perf bug
        that was adding ~10s to every dashboard refresh).
        """
        if not self._rooms_cache:
            now = time.time()
            if now - self._rooms_last_attempt >= self.ROOMS_RETRY_COOLDOWN:
                self._rooms_last_attempt = now
                self._rooms_cache = self.get_rooms()
        return self._rooms_cache
