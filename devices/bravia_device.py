"""Sony Bravia TV driver, using the local "sony/*" JSON-RPC API secured with
a Pre-Shared Key (PSK), the same API used by
https://github.com/custom-components/media_player.braviatv_psk

Setup on the TV (once):
  Settings > Network > Home Network Setup > Remote Start > On
  Settings > Network > Home Network Setup > IP Control > Authentication
    > Normal and Pre-Shared Key
  Settings > Network > Home Network Setup > IP Control > Pre-Shared Key > (your key)

API quirks:
  - All requests are POST with a JSON-RPC-ish body: {"id","method","version","params"}
  - Remote button presses (Home, Up, VolumeUp, ...) go through a separate
    SOAP/XML endpoint (/sony/IRCC) using an opaque base64 "IRCC code".
    We fetch the name->code mapping once via getRemoteControllerInfo and
    cache it, so any button the TV supports "just works" without a
    hardcoded table.

Config fields (in config.json):
  "base_url": "http://192.168.100.8"
  "psk": "<tv psk>"
  "mac": "2C:9C:58:9F:E2:23"   (optional; enables auto-recovery if the IP
                                 changes via DHCP — see network_scan.py)
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from .base import Device, _log_device_call

_IRCC_SOAP_TEMPLATE = """<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
<s:Body><u:X_SendIRCC xmlns:u="urn:schemas-sony-com:service:IRCC:1"><IRCCCode>{code}</IRCCCode></u:X_SendIRCC></s:Body>
</s:Envelope>"""


class BraviaDevice(Device):
    card_type = "tv"
    is_remote = True

    # How long to wait before retrying the (expensive, paginated) channel
    # list fetch after it fails - e.g. while the TV is off. Otherwise a
    # powered-off TV would pay this cost on every single 5s poll forever.
    CHANNEL_LIST_RETRY_COOLDOWN = 120

    def __init__(self, device_id, name, base_url, psk, timeout=5, **config):
        super().__init__(device_id, name, base_url=base_url, **config)
        self.base_url = self.init_http_base_url(base_url)
        self.psk = psk
        self.timeout = timeout
        # A persistent session lets consecutive calls in the same status()
        # poll (getPowerStatus, getVolumeInformation, getPlayingContentInfo)
        # reuse one TCP connection instead of a fresh handshake each time -
        # this alone was adding several seconds to every dashboard refresh.
        self._session = requests.Session()
        self._remote_commands = None  # cached name -> IRCC code map
        self._app_list = None  # cached app name -> uri map
        self._channel_list = None  # cached [{title, uri, dispNum}], lineup rarely changes
        self._channel_list_last_attempt = 0
        self._epg_state = {"running": False, "done": 0, "total": 0, "results": [], "cancelled": False}

    def _headers(self, content_type="application/json"):
        return {"X-Auth-PSK": self.psk, "Content-Type": content_type}

    def _post(self, endpoint, method, params=None, version="1.0"):
        def do_request():
            body = {"id": 1, "method": method, "version": version, "params": params or []}
            resp = self._session.post(
                f"{self.base_url}/sony/{endpoint}",
                json=body,
                headers=self._headers(),
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if "error" in data:
                raise RuntimeError(f"Sony API error: {data['error']}")
            return data.get("result")
        return self.request_with_reresolve(do_request, requests.RequestException)

    def is_on(self):
        try:
            result = self._post("system", "getPowerStatus")
            return result[0]["status"] == "active"
        except (requests.RequestException, RuntimeError, IndexError, KeyError):
            return False

    @_log_device_call("turn_on")
    def turn_on(self):
        self._post("system", "setPowerStatus", [{"status": True}])

    @_log_device_call("turn_off")
    def turn_off(self):
        self._post("system", "setPowerStatus", [{"status": False}])

    def _get_remote_commands(self):
        if self._remote_commands is None:
            try:
                result = self._post("system", "getRemoteControllerInfo")
                self._remote_commands = {c["name"]: c["value"] for c in result[1]}
            except (requests.RequestException, RuntimeError, IndexError, KeyError):
                return {}
        return self._remote_commands

    @_log_device_call("send_command")
    def send_command(self, command):
        commands = self._get_remote_commands()
        code = commands.get(command)
        if not code:
            raise ValueError(f"unknown remote command '{command}'")
        headers = self._headers("text/xml; charset=UTF-8")
        headers["SOAPACTION"] = '"urn:schemas-sony-com:service:IRCC:1#X_SendIRCC"'

        def do_request():
            self._session.post(
                f"{self.base_url}/sony/IRCC",
                data=_IRCC_SOAP_TEMPLATE.format(code=code),
                headers=headers,
                timeout=self.timeout,
            )
        self.request_with_reresolve(do_request, requests.RequestException)

    def get_volume_info(self):
        try:
            result = self._post("audio", "getVolumeInformation")
            for item in result[0]:
                if item.get("target") == "speaker":
                    return item
        except (requests.RequestException, RuntimeError, IndexError, KeyError):
            pass
        return {}

    def get_playing_content(self):
        try:
            return self._post("avContent", "getPlayingContentInfo")[0]
        except (requests.RequestException, RuntimeError, IndexError, KeyError):
            return {}

    def get_app_list(self):
        """Returns {app_name: uri}, cached after first successful fetch."""
        if self._app_list is None:
            try:
                result = self._post("appControl", "getApplicationList")
                self._app_list = {a["title"]: a["uri"] for a in result[0]}
            except (requests.RequestException, RuntimeError, IndexError, KeyError):
                return {}
        return self._app_list

    @_log_device_call("open_app")
    def open_app(self, uri):
        self._post("appControl", "setActiveApp", [{"uri": uri}])

    def get_channel_list(self):
        """Returns [{"title", "uri", "dispNum"}], cached after first
        successful fetch (TV channel lineups rarely change). If the TV is
        off/unreachable when this is called, we don't retry the whole
        paginated fetch on every single poll — only after a cooldown —
        otherwise a powered-off TV would pay this cost every 5s forever.
        """
        if self._channel_list is not None:
            return self._channel_list

        now = time.time()
        if now - self._channel_list_last_attempt < self.CHANNEL_LIST_RETRY_COOLDOWN:
            return []
        self._channel_list_last_attempt = now

        channels = []
        start_idx = 0
        try:
            while True:
                result = self._post(
                    "avContent",
                    "getContentList",
                    [{"source": "tv:dvbt", "stIdx": start_idx, "cnt": 50}],
                )
                page = result[0]
                if not page:
                    break
                channels.extend(
                    {"title": c["title"], "uri": c["uri"], "dispNum": c.get("dispNum")}
                    for c in page
                )
                start_idx = page[-1]["index"] + 1
                if len(page) < 50:
                    break
        except (requests.RequestException, RuntimeError, IndexError, KeyError):
            return []
        self._channel_list = channels
        return self._channel_list

    @_log_device_call("channel")
    def change_channel(self, uri):
        self._post("avContent", "setPlayContent", [{"uri": uri}])

    @_log_device_call("epg_scan")
    def start_epg_scan(self, settle_seconds=2.0):
        """Scans the "now playing" program on every channel by switching
        through them one by one. There is no local API for retrieving
        schedule data without tuning to each channel, so THIS IS DISRUPTIVE:
        it will visibly change the channel on the physical TV for the
        duration of the scan (can take several minutes for a large lineup),
        then restore whatever was playing before the scan started.

        Runs in a background thread; poll get_epg_state() for progress.
        """
        if self._epg_state["running"]:
            return  # a scan is already in progress
        thread = threading.Thread(target=self._run_epg_scan, args=(settle_seconds,), daemon=True)
        thread.start()

    def _run_epg_scan(self, settle_seconds):
        channels = self.get_channel_list()
        original_uri = self.get_playing_content().get("uri")
        self._epg_state = {
            "running": True,
            "done": 0,
            "total": len(channels),
            "results": [],
            "cancelled": False,
        }
        try:
            for channel in channels:
                if self._epg_state["cancelled"]:
                    break
                entry = {
                    "title": channel["title"],
                    "dispNum": channel.get("dispNum"),
                    "programTitle": None,
                    "startDateTime": None,
                    "durationSec": None,
                }
                try:
                    self.change_channel(channel["uri"])
                    time.sleep(settle_seconds)
                    info = self.get_playing_content()
                    entry["programTitle"] = info.get("programTitle")
                    entry["startDateTime"] = info.get("startDateTime")
                    entry["durationSec"] = info.get("durationSec")
                except (requests.RequestException, RuntimeError):
                    pass
                self._epg_state["results"].append(entry)
                self._epg_state["done"] += 1
        finally:
            if original_uri:
                try:
                    self.change_channel(original_uri)
                except (requests.RequestException, RuntimeError):
                    pass
            self._epg_state["running"] = False

    def get_epg_state(self):
        return self._epg_state

    @_log_device_call("cancel_epg_scan")
    def cancel_epg_scan(self):
        self._epg_state["cancelled"] = True

    def status(self):
        """Overridden (like the other "advanced" devices) to avoid the
        wasteful default flow of calling is_on() once for the base "on"
        field and then AGAIN inside extended_status() to decide whether to
        fetch volume/playing info. Each Sony JSON-RPC call takes ~1.5s on
        this TV, so that duplicate call alone was adding ~1.5s to every
        poll. The remaining independent calls (volume, playing content,
        remote command list) are fetched in parallel instead of one after
        another, since they don't depend on each other.
        """
        on = self.is_on()
        channels = self.get_channel_list()  # cached after first fetch

        volume_info, playing, commands = {}, {}, []
        if on:
            with ThreadPoolExecutor(max_workers=3) as pool:
                volume_future = pool.submit(self.get_volume_info)
                playing_future = pool.submit(self.get_playing_content)
                commands_future = pool.submit(lambda: sorted(self._get_remote_commands().keys()))
                volume_info = volume_future.result()
                playing = playing_future.result()
                commands = commands_future.result()

        return {
            "id": self.id,
            "name": self.name,
            "on": on,
            "cardType": self.card_type,
            "mac": self.mac,
            "supportsMode": self.supports_mode,
            "volume": volume_info.get("volume"),
            "muted": volume_info.get("mute"),
            "sourceTitle": playing.get("title"),
            "sourceUri": playing.get("uri"),
            "programTitle": playing.get("programTitle"),
            "programStart": playing.get("startDateTime"),
            "programDurationSec": playing.get("durationSec"),
            "availableCommands": commands,
            "channels": channels,
        }
