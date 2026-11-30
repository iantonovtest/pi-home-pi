"""A fake device that just remembers its state in memory.

Useful for building/testing the web page and automations before you
have real hardware wired up.
"""

from .base import Device


class MockDevice(Device):
    def __init__(self, device_id, name, initial_state=False, **config):
        super().__init__(device_id, name, **config)
        self._state = bool(initial_state)

    def turn_on(self):
        self._state = True

    def turn_off(self):
        self._state = False

    def is_on(self):
        return self._state
