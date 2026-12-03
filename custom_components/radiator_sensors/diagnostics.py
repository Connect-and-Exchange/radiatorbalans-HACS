"""Diagnostics of the Radiator Sensors integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from . import RadiatorConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: RadiatorConfigEntry
) -> dict[str, Any]:
    """Return the state of one site as the integration sees it."""
    hub = entry.runtime_data
    return {
        "entry": dict(entry.data),
        "radiators": [asdict(hub.radiators[number]) for number in sorted(hub.radiators)],
        "probes": [
            {
                **asdict(probe),
                "available": hub.probe_available(probe),
                "mapped": hub.probe_mapped(probe),
            }
            for _, probe in sorted(hub.probes.items())
        ],
        "boards": {
            topic: "Online" if online else "Offline"
            for topic, online in sorted(hub.lwt.items())
        },
        "board_power": {
            topic: asdict(power) for topic, power in sorted(hub.power.items())
        },
        "board_interval": dict(sorted(hub.interval.items())),
    }
