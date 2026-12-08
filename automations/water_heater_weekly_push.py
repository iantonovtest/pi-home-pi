"""Automation: push today's learned hot-water schedule to the water heater.

The learned per-weekday slots come from water_heater_weekly (84-day usage
history). The ESP controller holds one fixed 6-slot daily schedule with no
weekday awareness, so each day this swaps in that day's slots and enables
schedule mode. The manual dashboard push goes through the same
water_heater_weekly.apply_weekday() path (source="manual" vs "cron").
"""

from datetime import datetime
import traceback

import water_heater_weekly

from .base import Automation


class WaterHeaterWeeklyPush(Automation):
    """Push today's learned slots to the water heater at a fixed time."""

    def __init__(self, device_id="water_heater", push_time="00:05", basis="temp"):
        self.device_id = device_id
        self.push_time = push_time
        self.basis = basis
        self.name = f"weekly schedule push for {device_id}"

    def register(self, scheduler, devices):
        self.device = devices.get(self.device_id)
        if self.device is None:
            print(f"[automations] WARNING: device '{self.device_id}' not "
                  f"found, skipping {self.name}")
            return
        hour, minute = self.push_time.split(":")
        scheduler.add_job(
            self._push,
            "cron",
            hour=int(hour),
            minute=int(minute),
            id=f"{self.device_id}_weekly_push",
        )

    def _push(self):
        try:
            water_heater_weekly.apply_weekday(
                self.device, self.device_id,
                datetime.now().weekday(), self.basis, source="cron")
        except Exception:
            traceback.print_exc()
