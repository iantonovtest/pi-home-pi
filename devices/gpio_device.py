"""GPIO-controlled relay/switch, for wiring a relay board directly to the Pi.

Requires RPi.GPIO (only importable on the Pi itself, not on your dev machine).
Config fields (in config.json):
  "pin": <BCM pin number>
  "active_high": true/false  (whether HIGH = on; default true)
"""

from .base import Device

try:
    import RPi.GPIO as GPIO
    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    _HAS_GPIO = True
except ImportError:
    _HAS_GPIO = False


class GpioDevice(Device):
    def __init__(self, device_id, name, pin, active_high=True, **config):
        super().__init__(device_id, name, pin=pin, active_high=active_high, **config)
        self.pin = pin
        self.active_high = active_high
        self._state = False

        if _HAS_GPIO:
            GPIO.setup(self.pin, GPIO.OUT)
            self.turn_off()
        else:
            print(f"[gpio] WARNING: RPi.GPIO not available, {device_id} running in simulation mode")

    def _write(self, on: bool):
        if _HAS_GPIO:
            level = (GPIO.HIGH if on else GPIO.LOW) if self.active_high else (GPIO.LOW if on else GPIO.HIGH)
            GPIO.output(self.pin, level)
        self._state = on

    def turn_on(self):
        self._write(True)

    def turn_off(self):
        self._write(False)

    def is_on(self):
        return self._state
