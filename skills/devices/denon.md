# Denon (HEOS player + AVR telnet)

Id: `denon_ceol`. Driver `devices/heos.py` speaks two protocols: HEOS HTTP (playback) and AVR telnet port 23 @ 192.168.100.14 (amplifier).

## Fields
- HEOS: `playState` (play/...), `volume` (HEOS stream volume), `on` (card toggle = HEOS play/pause, NOT amplifier power).
- AVR: `power` (true/false), `input` (NET/BD/TV/AUX1/TUNER/GAME/DVD/CD/MPLAY), `mute`, `avVolume` (0-98), `sleepTimer` - ALWAYS null: SLP? unsupported by this firmware; never query it (burns the 3 s timeout).

## availableCommands
PowerOn, PowerOff, Mute, Unmute, VolumeUp, VolumeDown, Next, Previous, `Volume:<n>` (absolute, clamped 0-98), CDPlay, CDPause, CDNext, CDPrev, CDStop, Input:NET, Input:BD, Input:TV, Input:AUX1, Input:TUNER, Input:GAME, Input:DVD, Input:CD, Input:MPLAY.
PowerOn: retries PWON for ~15 s (receiver ignores commands while booting from standby).

## CD transport (telnet, verified 2026-11-30)
CDPlay=PS001, CDPause=PS000, CDNext=NX001, CDPrev=PR001, CDStop=ST001.
Fire-and-forget: the firmware sends no ack for these (a clean 200 means the command left the wire; it does NOT confirm the disc obeyed).
NO progress/metadata can be read back - exhaustively probed, all silent or "Command not recognized":
AVR NS? NT? ET? TT? NSE? NSA? (ET?->PWON, TT?->MUOFF, TM?->tuner band: not track data); HEOS get_now_playing / get_play_position / get_group_members. Do not build a progress UI against this firmware.

## Telnet quirks
- `SI?` (input) is flaky (~1/3 of queries time out) - status() spaces queries 0.2-0.3 s, batch-retries failures once, falls back to last-known value.
- MS? CV? SD? DC? SLP? ZM? NSE? NSA? all unsupported (3 s timeout each) - never add them to polling.
- The receiver drops rapid connect cycles; don't add more sequential queries than status() already issues.

## Card
`static/src/cards/heos.js` - input grid with active source highlighted, volume +/-5 steps, mute; shows "Vol -" when avVolume is null. When `input === "CD"` a transport row (Prev / Play / Pause / Next / Stop) renders between the mute row and the input grid; buttons POST the CD* commands via `applyCommandOptimistic(id, {}, cmd)` (no optimistic field - there is no transport state to settle against).
