# Sony Bravia TV

Id: `sony_tv`. ~150 remote commands - get the full list from `list_devices` (availableCommands); don't hardcode.

## Fields
on, muted, volume, sourceTitle, sourceUri, programTitle, programStart, programDurationSec.

## Control
- `mcp_home_control_send_tv_command` - any command by name: VolumeUp/VolumeDown, Mute, PowerOff, TvPower, WakeUp, inputs (Hdmi1-Hdmi4, Video1/Video2), nav (CursorUp/Down/Left/Right, DpadCenter, Enter, Exit, Return, Home), playback (Play, Pause, Next, Prev, Rewind, Forward), apps (Netflix, YouTube, GooglePlay).
- `mcp_home_control_get_tv_channels` + `mcp_home_control_change_tv_channel` - channel list comes from the TV; pass the URI back verbatim, never guess one.

## Notes
PSK auth in config.json (git-ignored); the docstring placeholder is redacted - do not restore it.
