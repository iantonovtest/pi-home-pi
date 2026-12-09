"""List of active automations. Add new ones here as you build them.

Example:
    from .scheduled_on_off import ScheduledOnOff
    AUTOMATIONS = [
        ScheduledOnOff("porch_light", on_time="19:00", off_time="06:30"),
    ]
"""

from .water_heater_nn_retrain import WaterHeaterNNRetrain
from .water_heater_weekly_push import WaterHeaterWeeklyPush

# from .scheduled_on_off import ScheduledOnOff

AUTOMATIONS = [
    # ScheduledOnOff("living_room_lamp", on_time="19:00", off_time="23:00"),
    # Push today's learned slots to the water heater daily. Change
    # push_time / basis here, or comment out to disable the auto-push.
    WaterHeaterWeeklyPush("water_heater", push_time="00:05", basis="temp"),
    # Retrain the water-heater NN weekly (Sunday, after the push).
    # Rewrites ml/water_heater_nn.json only — never pushes to the ESP.
    WaterHeaterNNRetrain("water_heater", day_of_week="sun", run_time="00:20"),
]


def register_all(scheduler, devices):
    for automation in AUTOMATIONS:
        automation.register(scheduler, devices)
        print(f"[automations] registered: {automation.name}")
