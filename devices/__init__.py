"""Device registry: maps a "type" string (used in config.json) to a class,
and loads all configured devices into a dict keyed by device id.
"""

import json
import os

from .mock import MockDevice
from .gpio_device import GpioDevice
from .http_device import HttpDevice
from .ventilation_device import VentilationDevice
from .daikin_device import DaikinDevice
from .bravia_device import BraviaDevice
from .air_purifier_device import AirPurifierDevice
from .vacuum_device import VacuumDevice
from .shelly_em_device import ShellyEmDevice
from .water_heater_device import WaterHeaterDevice
from .heos import HeosDevice

DEVICE_TYPES = {
    "mock": MockDevice,
    "gpio": GpioDevice,
    "http": HttpDevice,
    "ventilation": VentilationDevice,
    "daikin": DaikinDevice,
    "bravia": BraviaDevice,
    "air_purifier": AirPurifierDevice,
    "vacuum": VacuumDevice,
    "shelly_em": ShellyEmDevice,
    "water_heater": WaterHeaterDevice,
    "heos": HeosDevice,
}


def load_devices(config_path="config.json"):
    if not os.path.exists(config_path):
        return {}

    with open(config_path, "r") as f:
        cfg = json.load(f)

    devices = {}
    for entry in cfg.get("devices", []):
        entry = dict(entry)
        device_type = entry.pop("type")
        device_id = entry.pop("id")
        name = entry.pop("name")
        cls = DEVICE_TYPES.get(device_type)
        if cls is None:
            print(f"[devices] WARNING: unknown device type '{device_type}' for id '{device_id}', skipping")
            continue
        devices[device_id] = cls(device_id, name, **entry)

    return devices
