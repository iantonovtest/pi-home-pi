"""List of active automations. Add new ones here as you build them.

Example:
    from .scheduled_on_off import ScheduledOnOff
    AUTOMATIONS = [
        ScheduledOnOff("porch_light", on_time="19:00", off_time="06:30"),
    ]
"""

# from .scheduled_on_off import ScheduledOnOff

AUTOMATIONS = [
    # ScheduledOnOff("living_room_lamp", on_time="19:00", off_time="23:00"),
]


def register_all(scheduler, devices):
    for automation in AUTOMATIONS:
        automation.register(scheduler, devices)
        print(f"[automations] registered: {automation.name}")
