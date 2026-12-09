"""Automation: weekly retrain of the water-heater draw-prediction NN.

Retrains ml/water_heater_nn.json from the last 84 days of tank
temperature history in home.db — the exact pipeline the manual
dashboard button uses (POST .../waterheater/retrain). Runs in a
separate python process (so the GIL-bound training can't starve the
UI); live progress is served by
GET /api/devices/<id>/waterheater/retrain and persisted in
water_heater_nn_retrain.json.

Retraining only overwrites the weights. It NEVER pushes a schedule to
the ESP — the NN schedule still needs a manual push (review first).
"""

import traceback

from .base import Automation


class WaterHeaterNNRetrain(Automation):
    """Retrain the water-heater NN weekly (default: Sunday 00:20,
    right after the 00:05 schedule push)."""

    def __init__(self, device_id="water_heater", day_of_week="sun",
                 run_time="00:20", days=84):
        self.device_id = device_id
        self.day_of_week = day_of_week
        self.run_time = run_time
        self.days = days
        self.name = f"water-heater NN retrain ({day_of_week} {run_time})"

    def register(self, scheduler, devices):
        if self.device_id not in devices:
            print(f"[automations] WARNING: device '{self.device_id}' not "
                  f"found, skipping {self.name}")
            return
        hour, minute = self.run_time.split(":")
        scheduler.add_job(
            self._run,
            "cron",
            day_of_week=self.day_of_week,
            hour=int(hour),
            minute=int(minute),
            id=f"{self.device_id}_nn_retrain",
            max_instances=1,
            coalesce=True,
        )

    def _run(self):
        try:
            # Lazy import: ml.train_water_heater is independent of the
            # app, but by the time the job fires the whole app is loaded
            # anyway (it also invalidates the weekly profile cache).
            from ml import train_water_heater
            started, _status = train_water_heater.start_retrain(
                source="cron", days=self.days)
            print(f"[automations] water-heater NN retrain: "
                  f"{'started' if started else 'already running'}")
        except Exception:
            traceback.print_exc()
