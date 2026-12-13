# DSI kiosk dashboard

Shows `http://localhost:8080/display` fullscreen on the DSI panel via
labwc + chromium, started at boot on tty1.

## Display page tabs
`/display` (`templates/display.html` + `static/src/display.js`) has two tabs
in its header:
- **System** — the original metrics tiles (CPU/temp/mem/SD/IP/disk I/O) plus
  the Device API calls log.
- **Home** — embeds the main dashboard (`/`) in an iframe so the device
  control cards show; `display.js` hides the embedded `.page-header` and
  lazy-loads the iframe on first tap.

The chosen tab is remembered in `localStorage` (`displayTab`) and can be
forced with a `#system` / `#home` URL hash. After editing the display
template/CSS/JS, restart `home-display` so chromium drops its cached copy.

## Files
- `home-display.service` — systemd unit, runs labwc as `ivo` on /dev/tty1.
- `labwc-autostart` — labwc autostart script; waits for the web server,
  then opens chromium in kiosk mode.

## Install (on the Pi)
```bash
mkdir -p ~/.config/labwc
cp kiosk/labwc-autostart ~/.config/labwc/autostart
chmod +x ~/.config/labwc/autostart
sudo cp kiosk/home-display.service /etc/systemd/system/
# getty@tty1 must NOT run — mask it or labwc can never take the tty:
sudo systemctl mask getty@tty1
sudo systemctl daemon-reload
sudo systemctl enable --now home-display
```

## Pitfalls learned the hard way
- `getty@tty1` (agetty) holding the tty makes labwc's session never become
  active → labwc exits instantly with "Timeout waiting session to become
  active". Masking getty@tty1 is required, not optional.
- The autologin drop-in (`getty@tty1.service.d/autologin.conf`) was disabled
  (renamed `.disabled`) when the kiosk was set up.
- Panel native mode is 800x480; the display page is fluid so it adapts.
- "Failed to parse EDID" in labwc logs is benign on DSI panels.