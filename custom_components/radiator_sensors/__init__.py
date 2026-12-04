"""Radiator Sensors: radiators on top of the DS18B20 probes of the sensor boards.

The sensor boards announce themselves and their probes to Home Assistant by MQTT
discovery. This integration adds the radiator: the user maps each probe to a
radiator and a side, and gets a device per radiator with inlet temperature,
outlet temperature and the difference. The mapping lives on the broker, so the
HMI uses the same one.
"""

from __future__ import annotations

from datetime import datetime

import voluptuous as vol

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType

from .const import (
    BOARD_KEYS,
    CONF_BASE,
    CONF_RADIATORS,
    CONF_SEEDED,
    CONF_SITE,
    DEFAULT_RADIATORS,
    DOMAIN,
    GROUP_FLOOR_PREFIX,
    GROUP_PLANT,
    MAX_FLOOR_LOOP,
    PLANT_KEYS,
    PROBE_ID_RE,
    SETTLE_SECONDS,
    SIDES,
)
from .entity import radiator_device_identifier
from .frontend import async_register_cards
from .hub import REMOVED, UPDATED, RadiatorHub

type RadiatorConfigEntry = ConfigEntry[RadiatorHub]

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_MAP_PROBE = "map_probe"
SERVICE_UNMAP_PROBE = "unmap_probe"
SERVICE_MAP_PLANT_PROBE = "map_plant_probe"
SERVICE_MAP_FLOOR_PROBE = "map_floor_probe"
ATTR_POINT = "point"
ATTR_LOOP = "loop"
ATTR_PROBE_ID = "probe_id"
ATTR_RADIATOR = "radiator"
ATTR_SIDE = "side"
ATTR_SITE = "site"

_PROBE_ID = vol.All(cv.string, vol.Upper, vol.Match(PROBE_ID_RE))

MAP_PROBE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PROBE_ID): _PROBE_ID,
        vol.Required(ATTR_RADIATOR): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Required(ATTR_SIDE): vol.In(SIDES),
        vol.Optional(ATTR_SITE): cv.string,
    }
)
MAP_PLANT_PROBE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PROBE_ID): _PROBE_ID,
        vol.Required(ATTR_POINT): vol.In(PLANT_KEYS),
        vol.Optional(ATTR_SITE): cv.string,
    }
)
MAP_FLOOR_PROBE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PROBE_ID): _PROBE_ID,
        vol.Required(ATTR_LOOP): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=MAX_FLOOR_LOOP)
        ),
        vol.Required(ATTR_SIDE): vol.In(SIDES),
        vol.Optional(ATTR_SITE): cv.string,
    }
)
UNMAP_PROBE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_PROBE_ID): _PROBE_ID,
        vol.Optional(ATTR_SITE): cv.string,
    }
)


@callback
def _hub_for_call(hass: HomeAssistant, call: ServiceCall) -> RadiatorHub:
    entries: list[RadiatorConfigEntry] = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    site = call.data.get(ATTR_SITE)
    if site is not None:
        entries = [entry for entry in entries if entry.data[CONF_SITE] == site]
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="no_site"
        )
    if len(entries) > 1:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="site_required"
        )
    return entries[0].runtime_data


@callback
def _remove_unmapped_places(
    hass: HomeAssistant, entry: RadiatorConfigEntry, hub: RadiatorHub
) -> None:
    """Remove what an earlier run made for places that have no probe any more.

    The heat pump, the manifold and the floor loops exist only where a probe
    is mapped. While Home Assistant runs, a cleared place only becomes
    unavailable, so a probe can be replaced without losing the entity; what
    is still without a probe at the next start is removed here. Entities made
    in this run are left alone.
    """
    site = hub.site
    prefixes = (f"{site}_{GROUP_PLANT}_", f"{site}_{GROUP_FLOOR_PREFIX}")
    wanted = {hub.place_unique_id(group, key) for group, key in hub.place_keys()}
    groups = hub.groups
    for group in groups:
        # What says something about the boards behind the device stays with it.
        for key in BOARD_KEYS:
            wanted.add(hub.place_unique_id(group, key))
    entity_registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        unique_id = entity.unique_id
        if (
            unique_id.startswith(prefixes)
            and unique_id not in wanted
            and unique_id not in hub.place_entities
        ):
            entity_registry.async_remove(entity.entity_id)
    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        for domain, identifier in device.identifiers:
            if domain != DOMAIN:
                continue
            group = identifier[len(site) + 1 :] if identifier.startswith(f"{site}_") else ""
            if group != GROUP_PLANT and not group.startswith(GROUP_FLOOR_PREFIX):
                continue
            if group not in groups and not any(
                unique_id.startswith(f"{identifier}_") for unique_id in hub.place_entities
            ):
                device_registry.async_remove_device(device.id)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services."""

    async def map_probe(call: ServiceCall) -> None:
        hub = _hub_for_call(hass, call)
        number = call.data[ATTR_RADIATOR]
        if number not in hub.radiators:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_radiator",
                translation_placeholders={"radiator": str(number)},
            )
        await hub.async_map_probe(call.data[ATTR_PROBE_ID], number, call.data[ATTR_SIDE])

    async def unmap_probe(call: ServiceCall) -> None:
        hub = _hub_for_call(hass, call)
        await hub.async_unmap_probe(call.data[ATTR_PROBE_ID])

    async def map_plant_probe(call: ServiceCall) -> None:
        hub = _hub_for_call(hass, call)
        await hub.async_map_plant(call.data[ATTR_PROBE_ID], call.data[ATTR_POINT])

    async def map_floor_probe(call: ServiceCall) -> None:
        hub = _hub_for_call(hass, call)
        await hub.async_map_floor(
            call.data[ATTR_PROBE_ID], call.data[ATTR_LOOP], call.data[ATTR_SIDE]
        )

    await async_register_cards(hass)

    hass.services.async_register(DOMAIN, SERVICE_MAP_PROBE, map_probe, MAP_PROBE_SCHEMA)
    hass.services.async_register(
        DOMAIN, SERVICE_MAP_PLANT_PROBE, map_plant_probe, MAP_PLANT_PROBE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_MAP_FLOOR_PROBE, map_floor_probe, MAP_FLOOR_PROBE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_UNMAP_PROBE, unmap_probe, UNMAP_PROBE_SCHEMA
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RadiatorConfigEntry) -> bool:
    """Set up one site."""
    if not await mqtt.async_wait_for_mqtt_client(hass):
        raise ConfigEntryNotReady("The MQTT integration is not available")

    site: str = entry.data[CONF_SITE]
    hub = RadiatorHub(hass, entry.entry_id, site, entry.data[CONF_BASE])
    entry.runtime_data = hub
    device_registry = dr.async_get(hass)

    @callback
    def radiator_changed(number: int, kind: str) -> None:
        """Keep the device of a radiator in step with the broker."""
        device = device_registry.async_get_device(
            identifiers={radiator_device_identifier(site, number)}
        )
        if device is None:
            return
        if kind == REMOVED:
            device_registry.async_remove_device(device.id)
        elif kind == UPDATED:
            device_registry.async_update_device(
                device.id, name=hub.radiators[number].name
            )

    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_radiators, radiator_changed)
    )

    # The sensor platform listens for radiators before the first message arrives.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await hub.async_start()
    entry.async_on_unload(hub.async_stop)

    settle_timer: CALLBACK_TYPE | None = None
    has_settled = False

    async def settled(_now: datetime) -> None:
        """Run once the broker has delivered its retained messages."""
        nonlocal settle_timer, has_settled
        settle_timer = None
        if has_settled or not mqtt.is_connected(hass):
            return
        has_settled = True
        if not entry.data.get(CONF_SEEDED):
            # First start: create the radiators the user asked for. Radiators
            # the broker already holds keep their names.
            await hub.async_seed(entry.data.get(CONF_RADIATORS, DEFAULT_RADIATORS))
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_SEEDED: True}
            )
        if hub.probes or hub.radiators:
            _remove_unmapped_places(hass, entry, hub)
        if not hub.radiators:
            # Nothing arrived at all: do not take that as "all removed".
            return
        # Radiators that were removed on the broker while Home Assistant was off.
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
            for domain, identifier in device.identifiers:
                if domain != DOMAIN or not identifier.startswith(f"{site}_radiator_"):
                    continue
                try:
                    number = int(identifier.rsplit("_", 1)[1])
                except ValueError:
                    continue
                if number not in hub.radiators:
                    device_registry.async_remove_device(device.id)

    @callback
    def connection_changed(connected: bool) -> None:
        """Wait for the retained messages each time the broker connects."""
        nonlocal settle_timer
        if settle_timer is not None:
            settle_timer()
            settle_timer = None
        if connected and not has_settled:
            settle_timer = async_call_later(hass, SETTLE_SECONDS, settled)

    @callback
    def cancel_settle() -> None:
        if settle_timer is not None:
            settle_timer()

    entry.async_on_unload(
        mqtt.async_subscribe_connection_status(hass, connection_changed)
    )
    entry.async_on_unload(cancel_settle)
    connection_changed(mqtt.is_connected(hass))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RadiatorConfigEntry) -> bool:
    """Unload one site."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
