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

The same host also runs the Denon AVR control protocol on TCP 23 (telnet),
plain ASCII "COMMAND+CR" -> "RESPONSE+CR" (Denon RS-232 protocol). This
firmware supports a subset only (verified 2026-11-30):
  PW? -> PWON|PWSTANDBY      real power state (HEOS has no power state)
  MV? -> MV**                master volume 00-98 (80 = 0 dB, 00 = min)
  MU? -> MUON|MUOFF          master mute
  SI? -> SI<INPUT>           current input (SINET, SIBD, SIAUX1, ...)
  SLP? -> SLPOFF|SLP***      sleep timer (*** = minutes 001-120)
  set: PWON, PWSTANDBY, MUON, MUOFF, SI<T>, SLP***, MV**
  CD transport is driven via the HEOS API, NOT the AVR telnet layer
  (set_play_state state=play|pause|stop, play_next, play_previous):
  the CEOL N12 is a HEOS network CD receiver and its CD transport
  ignores AVR PS/NX/PR/ST codes (they return a generic BDSTATUS dump
  with no effect). NOTE: this firmware exposes NO track
  title/number/elapsed/total query (HEOS get_now_playing and
  get_play_position -> 'Command not recognized'), so track progress
  cannot be read back.
  NOT supported (no reply): MS?, CV?, SD?, DC?, ZM?, NSE?, NSA? — do not use.
  NOTE: wait 1s after PWON before the next command (protocol rule).
One short connection per command, like the HEOS layer.

Config fields (in config.json):
  "base_url": "http://192.168.100.14"   (any URL on the HEOS host; the CLI
                                         always speaks on port 1255, the AVR
                                         protocol on port 23)
  "mac": "00:06:78:df:37:1b"            (optional; enables IP self-healing
                                         via network_scan.py)
"""

import itertools
import json
import socket
import threading
import time
from urllib.parse import urlsplit

from .base import Device, _log_device_call

HEOS_PORT = 1255
AVR_PORT = 23
_COMMAND_TIMEOUT = 3.0
_AVR_TIMEOUT = 3.0

_RELATIVE_VOLUME_STEP = 1


class HeosDevice(Device):
    card_type = "heos"
    is_remote = True

    # HEOS is a speaker: "off" means pause, not power-down (the CLI has no
    # power state, only play/pause/stop). The AVR telnet layer adds real
    # power control (PWON/PWSTANDBY) as commands, not as the card toggle.
    def __init__(self, device_id, name, base_url, timeout=_COMMAND_TIMEOUT, **config):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.timeout = timeout
        self._rid = itertools.count(1)
        self._pid = None  # numeric player id, resolved lazically
        self._last_avr = {}  # last-known AVR values (fallback when telnet drops)
        self._avr_lock = threading.Lock()  # serialize AVR telnet round-trips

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

    # ---------- AVR telnet layer (TCP 23) ----------

    def _avr(self, command):
        """Sends one AVR command over telnet :23 (ASCII + CR terminator) and
        returns the response text stripped of terminators, or None when the
        firmware does not answer (unsupported command). Raises OSError on
        connect failure."""
        host = urlsplit(self.base_url).hostname
        # The receiver's telnet server is single-session and keeps buffered
        # output across connections. The background status poller and the
        # command handler share this device instance on different threads,
        # so serialize every AVR round-trip and drain any stale buffered
        # reply before sending - otherwise one thread can read the other's
        # response (e.g. a phantom "PWON" while the unit is really in
        # standby).
        with self._avr_lock:
            with socket.create_connection((host, AVR_PORT), timeout=_AVR_TIMEOUT) as sock:
                # Clear leftover output from earlier/interrupted connections.
                sock.settimeout(0.15)
                try:
                    while sock.recv(4096):
                        pass
                except OSError:
                    pass
                sock.settimeout(_AVR_TIMEOUT)
                sock.sendall(command.encode("ascii") + b"\r")
                buf = b""
                try:
                    while b"\r" not in buf:
                        chunk = sock.recv(512)
                        if not chunk:
                            break
                        buf += chunk
                        if len(buf) > 4096:
                            break
                except socket.timeout:
                    pass
        text = buf.decode("ascii", errors="replace").strip("\r\n")
        return text or None

    def _avr_query(self, command):
        """_avr() that swallows transport errors (receiver telnet down) —
        used for status fields so the poller degrades gracefully. The AVR
        drops rapid connect/disconnect cycles, so queries are spaced and
        retried once on failure or silence."""
        result = None
        for _ in range(2):
            try:
                result = self._avr(command)
            except OSError:
                result = None
            if result is not None:
                return result
            time.sleep(0.5)
        return result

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

    @_log_device_call("turn_on")
    def turn_on(self):
        self._call(f"heos://player/set_play_state?pid={self._get_pid()}&state=play")

    @_log_device_call("turn_off")
    def turn_off(self):
        self._call(f"heos://player/set_play_state?pid={self._get_pid()}&state=pause")

    # ---------- commands & controls ----------

    def _get_level(self):
        _, params = self._call(f"heos://player/get_volume?pid={self._get_pid()}")
        return int(params.get("level", 0))

    def _ensure_power_on(self):
        """Bring the unit out of standby if needed (idempotent, fast when on).

        PWON is idempotent, but the receiver ignores it during the
        standby->off transition, so after the first send we re-send until
        PW? reports ON (up to ~15s)."""
        def _stable_on():
            # Two consecutive ON reads filter a single flaky "PWON" blip -
            # the CEOL telnet occasionally reports a stale ON state on its own.
            return (self._avr_query("PW?") == "PWON"
                    and self._avr_query("PW?") == "PWON")
        if _stable_on():
            return
        self._avr("PWON")
        # Protocol: wait 1s after PWON before the next command.
        for _ in range(20):
            time.sleep(1.0)
            if _stable_on():
                return
            self._avr("PWON")

    def _wait_heos_ready(self, timeout=20.0):
        """After power-on the HEOS network stack takes a few seconds to come
        up; until then get_players / set_play_state fail with a connect
        error. Poll until the player list responds and return the pid, or
        raise the last error if it never does within `timeout` seconds."""
        last = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                return self._get_pid()
            except Exception as e:  # URLError / OSError / RuntimeError
                last = e
                time.sleep(1.0)
        if last is not None:
            raise last
        return self._get_pid()

    def _wait_playing(self, pid, timeout=12.0):
        """After set_play_state play the state settles over ~2s
        (stop -> unknown -> play). Poll until it reports play so the
        command does not report success while the radio is still silent."""
        deadline = time.time() + timeout
        last = "stop"
        while time.time() < deadline:
            try:
                _, p = self._call(
                    f"heos://player/get_play_state?pid={pid}"
                )
                last = p.get("state") or last
                if last == "play":
                    return last
            except Exception:
                pass
            time.sleep(1.0)
        return last

    @_log_device_call("send_command")
    def send_command(self, command):
        if command == "VolumeUp":
            self.set_volume(self._get_level() + _RELATIVE_VOLUME_STEP)
        elif command == "VolumeDown":
            self.set_volume(self._get_level() - _RELATIVE_VOLUME_STEP)
        elif command == "Next":
            self._call(f"heos://player/play_next?pid={self._get_pid()}")
        elif command == "Previous":
            self._call(f"heos://player/play_previous?pid={self._get_pid()}")
        elif command == "PowerOn":
            self._ensure_power_on()
        elif command == "PowerOff":
            self._avr("PWSTANDBY")
        elif command == "Mute":
            self._avr("MUON")
        elif command == "Unmute":
            self._avr("MUOFF")
        elif command.startswith("Input:"):
            # e.g. "Input:BD", "Input:AUX1", "Input:NET". Picking a source
            # implies the unit should be on, so power it up first (no-op when
            # already on) - SI X is otherwise ignored while in standby.
            self._ensure_power_on()
            self._avr("SI" + command[6:])
            if command == "Input:NET":
                # Internet radio is the HEOS network source: switching the
                # input alone yields silence unless HEOS is actually playing,
                # so start/resume the last HEOS source. Only do this once the
                # HEOS stack is up (it lags the physical power-on).
                pid = self._wait_heos_ready()
                # set_play_state both powers the CEOL on and starts the HEOS
                # stream, but only once the player is fully up - it lags
                # power-on by ~10s and a too-early send is silently dropped.
                # Re-send until it actually reports play.
                state = "stop"
                for _attempt in range(3):
                    self._call(
                        f"heos://player/set_play_state?pid={pid}&state=play"
                    )
                    state = self._wait_playing(pid, timeout=7.0)
                    if state == "play":
                        break
                    time.sleep(2.0)
        elif command.startswith("Volume:"):
            # e.g. "Volume:32" -> absolute AVR master level 00-98
            level = int(command[7:])
            self._avr("MV%02d" % max(0, min(98, level)))
        elif command == "CDPlay":
            self._call(f"heos://player/set_play_state?pid={self._get_pid()}&state=play")
        elif command == "CDPause":
            self._call(f"heos://player/set_play_state?pid={self._get_pid()}&state=pause")
        elif command == "CDNext":
            self._call(f"heos://player/play_next?pid={self._get_pid()}")
        elif command == "CDPrev":
            self._call(f"heos://player/play_previous?pid={self._get_pid()}")
        elif command == "CDStop":
            self._call(f"heos://player/set_play_state?pid={self._get_pid()}&state=stop")
        else:
            raise ValueError(f"unknown HEOS command '{command}'")

    @_log_device_call("volume")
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

        # AVR layer (telnet:23): real power / input / mute / master volume.
        # (SLP? is unsupported on this firmware - it always burns the full
        # timeout - so sleepTimer stays None.) The AVR drops rapid connect
        # cycles, so queries are spaced and failures retried once as a batch;
        # a field that still fails falls back to the last known good value.
        raw = {}
        for cmd in ("PW?", "SI?", "MU?", "MV?"):
            try:
                raw[cmd] = self._avr(cmd)
            except OSError:
                raw[cmd] = None
            time.sleep(0.3)
        failed = [c for c, v in raw.items() if v is None]
        if failed:
            time.sleep(0.5)
            for cmd in failed:
                try:
                    raw[cmd] = self._avr(cmd)
                except OSError:
                    raw[cmd] = None
                time.sleep(0.3)

        pw = raw.get("PW?")
        power = (pw == "PWON") if pw is not None else self._last_avr.get("power")
        si = raw.get("SI?")
        input_src = (
            si[2:] if si and si.startswith("SI") else self._last_avr.get("input")
        )
        mu = raw.get("MU?")
        mute = (mu == "MUON") if mu is not None else self._last_avr.get("mute")
        mv = raw.get("MV?")
        av_volume = (
            int(mv[2:])
            if mv and mv.startswith("MV") and mv[2:].isdigit()
            else self._last_avr.get("avVolume")
        )
        sleep_timer = None

        if power is not None:
            self._last_avr["power"] = power
        if input_src is not None:
            self._last_avr["input"] = input_src
        if mute is not None:
            self._last_avr["mute"] = mute
        if av_volume is not None:
            self._last_avr["avVolume"] = av_volume

        return {
            "id": self.id,
            "name": self.name,
            "on": play_state == "play",
            "cardType": self.card_type,
            "mac": self.mac,
            "supportsMode": self.supports_mode,
            "playState": play_state,
            "volume": int(volume_params.get("level", 0)),
            "power": power,
            "input": input_src,
            "mute": mute,
            "avVolume": av_volume,
            "sleepTimer": sleep_timer,
            "availableCommands": [
                "VolumeUp",
                "VolumeDown",
                "Next",
                "Previous",
                "PowerOn",
                "PowerOff",
                "Mute",
                "Unmute",
                "CDPlay",
                "CDPause",
                "CDNext",
                "CDPrev",
                "CDStop",
                "Input:NET",
                "Input:BD",
                "Input:TV",
                "Input:AUX1",
                "Input:TUNER",
                "Input:GAME",
                "Input:DVD",
                "Input:CD",
                "Input:MPLAY",
            ],
        }
