"""Constants of the Radiator Sensors integration."""

from __future__ import annotations

import re
from typing import Final

DOMAIN: Final = "radiator_sensors"

CONF_SITE: Final = "site"
CONF_BASE: Final = "base"
CONF_RADIATORS: Final = "radiators"
CONF_SEEDED: Final = "seeded"

DEFAULT_SITE: Final = "home"
DEFAULT_BASE: Final = "cande-rs"
DEFAULT_RADIATORS: Final = 15
MAX_RADIATORS: Final = 99

SIDE_INLET: Final = "inlet"
SIDE_OUTLET: Final = "outlet"
SIDES: Final = (SIDE_INLET, SIDE_OUTLET)

# Measuring points of the heat pump drawing: {"plant": "<key>"} in a probe's
# map (project documentation, 5.10). The order is the one of the 7" HMI.
PLANT_KEYS: Final = (
    "hp_supply",
    "hp_return",
    "buffer_in",
    "buffer_out",
    "buffer_tank",
    "system_supply",
    "system_return",
)
# Differences on the heat pump device: name -> (minuend, subtrahend).
PLANT_DELTAS: Final = {
    "hp_delta": ("hp_supply", "hp_return"),
    "system_delta": ("system_supply", "system_return"),
}
DELTA: Final = "delta"

# Floor heating: {"floor": <n>, "side": ...}. Loop 0 is the manifold itself.
MAX_FLOOR_LOOP: Final = 32

# A group is what becomes one device beside the radiators: the heat pump, the
# manifold (floor_0) or one floor loop (floor_<n>).
GROUP_PLANT: Final = "plant"
GROUP_FLOOR_PREFIX: Final = "floor_"


def floor_group(loop: int) -> str:
    """Return the group of a floor loop; loop 0 is the manifold."""
    return f"{GROUP_FLOOR_PREFIX}{loop}"


def floor_loop_of(group: str) -> int | None:
    """Return the loop number of a floor group, None for another group."""
    if not group.startswith(GROUP_FLOOR_PREFIX):
        return None
    try:
        return int(group[len(GROUP_FLOOR_PREFIX) :])
    except ValueError:
        return None

# Battery state of a board, from the Power object of its state message (sensor
# firmware 1.12.0 and later; project documentation, 5.5). Levels from worst to
# best; "unknown" as a state is read as not known.
BATTERY_LEVELS: Final = ("empty", "low", "good", "full")
BATTERY_STATES: Final = ("charging", "full", "discharging")
BATTERY_CELLS: Final = ("liion", "lifepo4")
# Entities that say something about the boards behind a device.
KEY_ON_BATTERY: Final = "on_battery"
KEY_BATTERY_LOW: Final = "battery_low"
KEY_BATTERY: Final = "battery"
KEY_BATTERY_LEVEL: Final = "battery_level"
KEY_CHARGING: Final = "charging"
BOARD_KEYS: Final = (
    KEY_ON_BATTERY,
    KEY_BATTERY_LOW,
    KEY_BATTERY,
    KEY_BATTERY_LEVEL,
    KEY_CHARGING,
)

# The 64-bit 1-Wire ROM code of a probe: 16 upper-case hex digits.
PROBE_ID_RE: Final = re.compile(r"^[0-9A-F]{16}$")

# Seconds after the broker connects in which it delivers its retained messages.
# After that the integration knows which radiators exist.
SETTLE_SECONDS: Final = 5

# Silence: a probe whose temperature has not come for this long is not
# available, whatever its board's LWT says. Three intervals of the board plus
# 15 s, at least 120 s: the rule of the sensor firmware's own entities and of
# the HMI (project documentation, 5.7 and 5.9).
SILENCE_INTERVALS: Final = 3
SILENCE_MARGIN_SECONDS: Final = 15
SILENCE_MIN_SECONDS: Final = 120
# The longest interval a board can have (5.5); a larger number is not read.
MAX_INTERVAL_SECONDS: Final = 3600
