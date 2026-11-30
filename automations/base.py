"""Base class for automations.

To add a new automation:
1. Create a file in automations/, e.g. automations/porch_light.py
2. Subclass Automation, implement register(scheduler, devices)
   using APScheduler's `scheduler.add_job(...)` to hook in your logic
3. Add an instance of it to AUTOMATIONS list in automations/__init__.py
"""


class Automation:
    name = "unnamed automation"

    def register(self, scheduler, devices):
        """Called once at startup. Add jobs to `scheduler` here.
        `devices` is the dict of device_id -> Device instance.
        """
        raise NotImplementedError
