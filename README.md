# Home Control

A lightweight, expandable home-automation web server built for a
Raspberry Pi 2 Model B running Raspbian.

## Architecture

- `app.py` — Flask web server + JSON API
- `devices/` — device drivers (plugins). Each device type is one file:
  - `mock.py` — fake in-memory device, for testing without hardware
  - `gpio_device.py` — relay/switch wired directly to a GPIO pin
  - `http_device.py` — smart plugs with an HTTP API (Tasmota, Shelly, etc.)
- `automations/` — background logic (plugins), run via APScheduler
  - `scheduled_on_off.py` — example: turn a device on/off on a daily schedule
- `config.json` — declares which devices exist (no code changes needed to add one)
- `templates/`, `static/` — the web page (dark, mobile-friendly toggle switches)
- `home-control.service` — systemd unit to auto-start on boot

## Adding a device

Edit `config.json` and add an entry, e.g. for a GPIO relay on pin 17:

```json
{ "type": "gpio", "id": "porch_light", "name": "Porch Light", "pin": 17 }
```

or an HTTP smart plug:

```json
{
  "type": "http",
  "id": "lamp",
  "name": "Lamp",
  "base_url": "http://192.168.100.50"
}
```

Restart the service (or the app) and it shows up on the web page automatically.

## Adding a new device *type*

1. Create `devices/my_type.py`, subclass `Device` from `devices/base.py`,
   implement `turn_on`, `turn_off`, `is_on`.
2. Register it in `devices/__init__.py`'s `DEVICE_TYPES` dict.
3. Reference `"type": "my_type"` in `config.json`.

## Adding an automation

1. Create `automations/my_automation.py`, subclass `Automation` from
   `automations/base.py`, implement `register(scheduler, devices)` using
   APScheduler (`scheduler.add_job(...)`, cron/interval/date triggers all work).
2. Instantiate it in `automations/__init__.py`'s `AUTOMATIONS` list.

## Deploying to the Pi

From your dev machine, copy the project over (replace path/user as needed):

```powershell
scp -r .\pi-home pi@192.168.100.199:/home/pi/
```

SSH in and set up:

```bash
ssh pi@192.168.100.199
cd ~/pi-home
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python3 app.py   # test it: http://192.168.100.199:8080
```

If you're using GPIO devices, also install RPi.GPIO in the venv:

```bash
pip install RPi.GPIO
```

### Run on boot with systemd

```bash
sudo cp home-control.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now home-control.service
sudo systemctl status home-control.service
```

Logs: `journalctl -u home-control.service -f`

To deploy updates later, `scp` the changed files over and
`sudo systemctl restart home-control.service`.
