"""Example automation: turn a device on/off on a fixed daily schedule.

This is a template you can copy for time-based automations.
Configure it in automations/__init__.py by instantiating with the
device id and times you want.
"""

from .base import Automation


class ScheduledOnOff(Automation):
    """Turns `device_id` on at `on_time` and off at `off_time` every day.

    Times are strings in 24h "HH:MM" format, e.g. "18:30".
    """

    def __init__(self, device_id, on_time=None, off_time=None):
        self.device_id = device_id
        self.on_time = on_time
        self.off_time = off_time
        self.name = f"scheduled on/off for {device_id}"

    def register(self, scheduler, devices):
        device = devices.get(self.device_id)
        if device is None:
            print(f"[automations] WARNING: device '{self.device_id}' not found, skipping {self.name}")
            return

        if self.on_time:
            hour, minute = self.on_time.split(":")
            scheduler.add_job(
                device.turn_on,
                "cron",
                hour=int(hour),
                minute=int(minute),
                id=f"{self.device_id}_on",
            )

        if self.off_time:
            hour, minute = self.off_time.split(":")
            scheduler.add_job(
                device.turn_off,
                "cron",
                hour=int(hour),
                minute=int(minute),
                id=f"{self.device_id}_off",
            )
