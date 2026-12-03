"""Base entities of the Radiator Sensors integration."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import (
    BOARD_KEYS,
    DELTA,
    DOMAIN,
    GROUP_PLANT,
    SIDE_INLET,
    SIDE_OUTLET,
    floor_loop_of,
)
from .hub import RadiatorHub

FLOOR_AREAS = {0: "Ground floor", 1: "First floor", 2: "Second floor"}


def radiator_device_identifier(site: str, number: int) -> tuple[str, str]:
    """Return the device registry identifier of a radiator."""
    return (DOMAIN, f"{site}_radiator_{number}")


def site_device_identifier(site: str) -> tuple[str, str]:
    """Return the device registry identifier of the site."""
    return (DOMAIN, site)


def group_device_identifier(site: str, group: str) -> tuple[str, str]:
    """Return the device registry identifier of the heat pump, the manifold or a loop."""
    return (DOMAIN, f"{site}_{group}")


def group_device_info(site: str, group: str) -> DeviceInfo:
    """Return the device of a group; its name comes from the translations."""
    loop = floor_loop_of(group)
    if group == GROUP_PLANT:
        key, model, placeholders = "heat_pump", "Heat pump", None
    elif loop == 0:
        key, model, placeholders = "floor_manifold", "Floor heating manifold", None
    else:
        key, model, placeholders = "floor_loop", "Floor loop", {"number": str(loop)}
    info = DeviceInfo(
        identifiers={group_device_identifier(site, group)},
        translation_key=key,
        model=model,
        via_device=site_device_identifier(site),
    )
    if placeholders:
        info["translation_placeholders"] = placeholders
    return info


def group_translation_key(group: str, key: str) -> str:
    """Return the translation key of an entity of a group.

    The manifold calls its sides supply and return; a loop uses the names of
    a radiator; the heat pump has a name per point.
    """
    if key in BOARD_KEYS:
        return key  # about the boards behind the device: one name everywhere
    if group == GROUP_PLANT:
        return f"plant_{key}"
    if floor_loop_of(group) == 0 and key in (SIDE_INLET, SIDE_OUTLET):
        return "manifold_supply" if key == SIDE_INLET else "manifold_return"
    return key if key != DELTA else "delta"


class HubEntity(Entity):
    """Entity that is told of changes by the hub."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _signal: str

    def __init__(self, hub: RadiatorHub) -> None:
        """Initialize."""
        self._hub = hub

    async def async_added_to_hass(self) -> None:
        """Listen for changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._signal, self._changed)
        )

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()


class BoardsEntity:
    """Mixin for an entity about the boards behind a radiator or a group."""

    @property
    def _target(self) -> int | str:
        """Return the radiator number or the group name this entity is on."""
        number = getattr(self, "_number", None)
        return number if number is not None else self._group  # type: ignore[attr-defined]


class RadiatorEntity(HubEntity):
    """Entity on the device of one radiator."""

    def __init__(self, hub: RadiatorHub, number: int, key: str) -> None:
        """Initialize."""
        super().__init__(hub)
        self._number = number
        self._signal = hub.signal_radiator(number)
        self._attr_translation_key = key
        self._attr_unique_id = f"{hub.site}_radiator_{number}_{key}"
        radiator = hub.radiators[number]
        area = None
        if radiator.floor is not None:
            area = FLOOR_AREAS.get(radiator.floor, f"Floor {radiator.floor}")
        self._attr_device_info = DeviceInfo(
            identifiers={radiator_device_identifier(hub.site, number)},
            name=radiator.name,
            model="Radiator",
            suggested_area=area,
            via_device=site_device_identifier(hub.site),
        )


class GroupEntity(HubEntity):
    """Entity on the device of the heat pump, the manifold or a floor loop."""

    def __init__(self, hub: RadiatorHub, group: str, key: str) -> None:
        """Initialize."""
        super().__init__(hub)
        self._group = group
        self._key = key
        self._signal = hub.signal_group(group)
        self._attr_translation_key = group_translation_key(group, key)
        self._attr_unique_id = hub.place_unique_id(group, key)
        hub.place_entities.add(self._attr_unique_id)
        self._attr_device_info = group_device_info(hub.site, group)


class SiteEntity(HubEntity):
    """Entity on the device of the site."""

    def __init__(self, hub: RadiatorHub, key: str) -> None:
        """Initialize."""
        super().__init__(hub)
        self._key = key
        self._signal = hub.signal_site
        self._attr_translation_key = key
        self._attr_unique_id = f"{hub.site}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={site_device_identifier(hub.site)},
            name=f"Radiator Sensors {hub.site}",
            model="Site",
            entry_type=DeviceEntryType.SERVICE,
        )
