# Denon (HEOS player + AVR telnet)

Id: `denon_ceol` (Denon CEOL RCD-N12 — a HEOS network CD receiver, NOT a full AVR). Driver `devices/heos.py` speaks two protocols: HEOS CLI TCP 1255 (playback + CD transport) and AVR telnet port 23 @ 192.168.100.14 (power / volume / mute / input only).

## Fields
- HEOS: `playState` (play/...), `volume` (HEOS stream volume), `on` (card toggle = HEOS play/pause, NOT amplifier power).
- AVR: `power` (true/false), `input` (NET/BD/TV/AUX1/TUNER/GAME/DVD/CD/MPLAY), `mute`, `avVolume` (0-98), `sleepTimer` - ALWAYS null: SLP? unsupported by this firmware; never query it (burns the 3 s timeout).

## availableCommands
PowerOn, PowerOff, Mute, Unmute, VolumeUp, VolumeDown, Next, Previous, `Volume:<n>` (absolute, clamped 0-98), CDPlay, CDPause, CDNext, CDPrev, CDStop, Input:NET, Input:BD, Input:TV, Input:AUX1, Input:TUNER, Input:GAME, Input:DVD, Input:CD, Input:MPLAY.
PowerOn: retries PWON for ~15 s (receiver ignores commands while booting from standby).

## CD transport (HEOS, verified working 2026-11-30)
The CEOL RCD-N12's CD is a HEOS player: transport is driven via the HEOS CLI, NOT the AVR telnet layer. AVR `PS/NX/PR/ST` over telnet:23 are silently ignored (they return a generic `BDSTATUS` dump with no effect) — do not route CD commands through `_avr()`.
- CDPlay = `player/set_play_state?state=play`
- CDPause = `player/set_play_state?state=pause`
- CDStop = `player/set_play_state?state=stop`
- CDNext = `player/play_next`
- CDPrev = `player/play_previous`
Verified: play/pause/stop transition `get_play_state` (stop→play→pause→stop); next/prev return success (need a disc loaded to skip tracks).
NO progress/metadata can be read back — exhaustively probed, all "Command not recognized": HEOS `get_now_playing` / `get_play_position` / `get_group_members` (and AVR NS?/NT?/ET?/TT?/NSE?/NSA? are silent or return non-track data). Do not build a progress UI against this firmware.

## Telnet quirks
- `SI?` (input) is flaky (~1/3 of queries time out) - status() spaces queries 0.2-0.3 s, batch-retries failures once, falls back to last-known value.
- MS? CV? SD? DC? SLP? ZM? NSE? NSA? all unsupported (3 s timeout each) - never add them to polling.
- The receiver drops rapid connect cycles; don't add more sequential queries than status() already issues.

## Card
`static/src/cards/heos.js` - input grid with active source highlighted, volume +/-5 steps, mute; shows "Vol -" when avVolume is null. When `input === "CD"` a transport row (Prev / Play / Pause / Next / Stop) renders between the mute row and the input grid; buttons POST the CD* commands via `applyCommandOptimistic(id, {}, cmd)` (no optimistic field - there is no transport state to settle against).
