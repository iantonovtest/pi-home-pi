"""Denon/Marantz HEOS speaker driver, using the local HEOS CLI on TCP 1255.

The HEOS CLI is a plain-text line protocol with no auth:
  send:   "<rid> heos://path?attrs\n"
  recv:   "{\"heos\": {\"command\": ..., \"result\": \"success|fail\",
           \"message\": ...}, \"payload\": ...}\n"

Firmware-specific quirks (CEOL N12, v3.139.175 — verified 2026-11-29):
  - The reply line does NOT repeat the request id, and most results travel in
    the "message" query string ("pid=...&state=play"), not in "payload".
  - Per-player commands require the player's NUMERIC id ("pid"), not the MAC
    address (the MAC is rejected with "ID Not Valid"). get_players returns the
    full list; we pick the player whose ip matches ours and cache its pid.
  - play/pause is `player/set_play_state?pid=N&state=play|pause` (plain
    play/pause are "Command not recognized" on this build).
  - Volume set is `player/set_volume` (plain `volume` is not recognized);
    `volume_change`, `set_mute`, `get_now_playing` and the favourite list are
    not supported by this speaker.

Config fields (in config.json):
  "base_url": "http://192.168.100.14"   (any URL on the HEOS host; the CLI
                                         always speaks on port 1255)
  "mac": "00:06:78:df:37:1b"            (optional; enables IP self-healing
                                         via network_scan.py)
"""

import itertools
import json
import socket
from urllib.parse import urlsplit

from .base import Device

HEOS_PORT = 1255
_COMMAND_TIMEOUT = 3.0

_RELATIVE_VOLUME_STEP = 5


class HeosDevice(Device):
    card_type = "heos"
    is_remote = True

    # HEOS is a speaker: "off" means pause, not power-down (the CLI has no
    # power state, only play/pause/stop).
    def __init__(self, device_id, name, base_url, timeout=_COMMAND_TIMEOUT, **config):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.timeout = timeout
        self._rid = itertools.count(1)
        self._pid = None  # numeric player id, resolved lazically

    # ---------- protocol layer ----------

    def _host_port(self):
        parts = urlsplit(self.base_url)
        return parts.hostname, HEOS_PORT

    @staticmethod
    def _parse_message(message):
        """HEOS stuffs results into a query-string message: 'pid=N&state=play'."""
        params = {}
        for part in (message or "").split("&"):
            if "=" in part:
                key, _, value = part.partition("=")
                params[key] = value
        return params

    def _command(self, command):
        """Sends one HEOS CLI command and returns (payload, params).
        `params` is the parsed "message" query string (where this firmware
        reports results); `payload` is the JSON payload if there is one.
        A fresh short-lived TCP connection per command: the CLI is
        request/response and the players don't hold sessions we need.
        Raises OSError (with errno set) on connect/timeout failures so the
        base-class hard-offline / IP re-resolve logic works."""
        host, port = self._host_port()
        rid = next(self._rid)
        with socket.create_connection((host, port), timeout=self.timeout) as sock:
            sock.sendall(f"{rid} {command}\n".encode("utf-8"))
            buf = b""
            while b"\n" not in buf:
                chunk = sock.recv(4096)
                if not chunk:
                    raise OSError(f"HEOS connection to {host}:{port} closed")
                buf += chunk
                if len(buf) > 65536:
                    raise RuntimeError("HEOS response too large")
        line = buf.split(b"\n", 1)[0].decode("utf-8")
        prefix = f"{rid} "
        if line.startswith(prefix):  # some builds echo the request id
            line = line[len(prefix):]
        if not line.startswith("{"):
            raise RuntimeError(f"HEOS {command!r} -> {line!r}")
        result = json.loads(line)
        info = result.get("heos") or {}
        if info.get("result") != "success":
            raise RuntimeError(f"HEOS {command!r} failed: {info.get('message')!r}")
        return result.get("payload"), self._parse_message(info.get("message"))

    def _call(self, command):
        return self.request_with_reresolve(lambda: self._command(command), OSError)

    def _get_pid(self):
        """Resolves (and caches) the numeric player id for this host."""
        if self._pid is not None:
            return self._pid
        players, _ = self._call("heos://group/get_players")
        current_ip = self.current_ip()
        for player in players or []:
            if player.get("ip") == current_ip:
                self._pid = int(player["pid"])
                return self._pid
        # Fallback: single-player hosts report their own player first.
        if players:
            self._pid = int(players[0]["pid"])
        return self._pid

    def apply_resolved_ip(self, new_ip):
        self.base_url = self.base_url.replace(self.current_ip(), new_ip)
        # IP moved -> the cached pid was resolved for the old ip.
        self._pid = None

    # ---------- base interface ----------

    def is_on(self):
        _, params = self._call(f"heos://player/get_play_state?pid={self._get_pid()}")
        return params.get("state") == "play"

    def turn_on(self):
        self._call(f"heos://player/set_play_state?pid={self._get_pid()}&state=play")

    def turn_off(self):
        self._call(f"heos://player/set_play_state?pid={self._get_pid()}&state=pause")

    # ---------- commands & controls ----------

    def _get_level(self):
        _, params = self._call(f"heos://player/get_volume?pid={self._get_pid()}")
        return int(params.get("level", 0))

    def send_command(self, command):
        if command == "VolumeUp":
            self.set_volume(self._get_level() + _RELATIVE_VOLUME_STEP)
        elif command == "VolumeDown":
            self.set_volume(self._get_level() - _RELATIVE_VOLUME_STEP)
        elif command == "Next":
            self._call(f"heos://player/play_next?pid={self._get_pid()}")
        elif command == "Previous":
            self._call(f"heos://player/play_previous?pid={self._get_pid()}")
        else:
            raise ValueError(f"unknown HEOS command '{command}'")

    def set_volume(self, level):
        level = max(0, min(100, int(level)))
        self._call(f"heos://player/set_volume?pid={self._get_pid()}&level={level}")

    # ---------- status ----------

    def status(self):
        # Raises on failure so the poller reports the device offline.
        pid = self._get_pid()
        _, state_params = self._call(f"heos://player/get_play_state?pid={pid}")
        play_state = state_params.get("state")
        _, volume_params = self._call(f"heos://player/get_volume?pid={pid}")

        return {
            "id": self.id,
            "name": self.name,
            "on": play_state == "play",
            "cardType": self.card_type,
            "mac": self.mac,
            "supportsMode": self.supports_mode,
            "playState": play_state,
            "volume": int(volume_params.get("level", 0)),
            "availableCommands": ["VolumeUp", "VolumeDown", "Next", "Previous"],
        }
