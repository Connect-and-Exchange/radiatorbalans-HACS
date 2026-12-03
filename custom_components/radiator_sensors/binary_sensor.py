"""Binary sensors of the Radiator Sensors integration: board power per radiator.

The heat pump, the floor heating manifold and each floor loop get the same two
entities once one of their places has a probe.

A radiator's probes are read by one or two sensor boards. A board that runs on
its backup battery stops once the cell is empty, so each radiator shows whether
a board behind it is on battery and whether that battery is low. The values
come from the board's state message (sensor firmware 1.5.0 and later).
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RadiatorConfigEntry
from .const import KEY_BATTERY_LOW, KEY_CHARGING, KEY_ON_BATTERY
from .entity import BoardsEntity, GroupEntity, RadiatorEntity
from .hub import REMOVED, RadiatorHub

ON_BATTERY = KEY_ON_BATTERY
BATTERY_LOW = KEY_BATTERY_LOW


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RadiatorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors; radiators are added as they appear."""
    hub = entry.runtime_data
    known: set[int] = set()
    # "Charging" is made when a board behind the device first says whether it
    # charges (sensor firmware 1.12.0), so a site without such boards gets none.
    known_charging: set[int | str] = set()

    @callback
    def radiator_changed(number: int, kind: str) -> None:
        if kind == REMOVED:
            known.discard(number)
            known_charging.discard(number)
            return
        if number in known:
            return
        known.add(number)
        async_add_entities(
            [
                RadiatorBoardPower(hub, number, ON_BATTERY),
                RadiatorBoardPower(hub, number, BATTERY_LOW),
            ]
        )

    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_radiators, radiator_changed)
    )
    for number in sorted(hub.radiators):
        radiator_changed(number, "added")

    # Heat pump, manifold and floor loops: only once one of their places has a probe.
    known_groups: set[str] = set()

    @callback
    def places_changed() -> None:
        new: list[BinarySensorEntity] = []
        for group in sorted(hub.groups - known_groups):
            known_groups.add(group)
            new.append(GroupBoardPower(hub, group, ON_BATTERY))
            new.append(GroupBoardPower(hub, group, BATTERY_LOW))
        if new:
            async_add_entities(new)

    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_places, places_changed)
    )
    places_changed()

    @callback
    def charging_changed() -> None:
        new: list[BinarySensorEntity] = []
        for target in hub.battery_targets():
            if target in known_charging or not hub.charge_known(target):
                continue
            known_charging.add(target)
            new.append(
                GroupCharging(hub, target)
                if isinstance(target, str)
                else RadiatorCharging(hub, target)
            )
        if new:
            async_add_entities(new)

    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_site, charging_changed)
    )
    charging_changed()


class RadiatorBoardPower(RadiatorEntity, BinarySensorEntity):
    """On battery, or battery low, for the boards behind a radiator."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub, number: int, key: str) -> None:
        """Initialize."""
        super().__init__(hub, number, key)
        self._attr_device_class = (
            BinarySensorDeviceClass.PROBLEM
            if key == ON_BATTERY
            else BinarySensorDeviceClass.BATTERY
        )
        self._on_battery = key == ON_BATTERY

    @property
    def available(self) -> bool:
        """Return False when no side is mapped or no board's power is known."""
        return self._hub.radiator_power_known(self._number)

    @property
    def is_on(self) -> bool | None:
        """Return True when a board behind this radiator is in trouble."""
        if self._on_battery:
            return self._hub.radiator_on_battery(self._number)
        return self._hub.radiator_battery_low(self._number)


class GroupBoardPower(GroupEntity, BinarySensorEntity):
    """On battery, or battery low, for the boards behind the heat pump or a floor loop."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, hub, group: str, key: str) -> None:
        """Initialize."""
        super().__init__(hub, group, key)
        self._attr_device_class = (
            BinarySensorDeviceClass.PROBLEM
            if key == ON_BATTERY
            else BinarySensorDeviceClass.BATTERY
        )
        self._on_battery = key == ON_BATTERY

    @property
    def available(self) -> bool:
        """Return False when no place is mapped or no board's power is known."""
        return self._hub.group_power_known(self._group)

    @property
    def is_on(self) -> bool | None:
        """Return True when a board behind this device is in trouble."""
        if self._on_battery:
            return self._hub.group_on_battery(self._group)
        return self._hub.group_battery_low(self._group)


class _Charging(BoardsEntity, BinarySensorEntity):
    """On when a board behind a device is charging its cell."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Return False when no board behind the device says whether it charges."""
        return self._hub.charge_known(self._target)

    @property
    def is_on(self) -> bool | None:
        """Return True when a board behind this device is charging."""
        return self._hub.charging(self._target)


class RadiatorCharging(_Charging, RadiatorEntity):
    """Charging, for the boards behind a radiator."""

    def __init__(self, hub: RadiatorHub, number: int) -> None:
        """Initialize."""
        RadiatorEntity.__init__(self, hub, number, KEY_CHARGING)


class GroupCharging(_Charging, GroupEntity):
    """Charging, for the boards behind the heat pump, the manifold or a floor loop."""

    def __init__(self, hub: RadiatorHub, group: str) -> None:
        """Initialize."""
        GroupEntity.__init__(self, hub, group, KEY_CHARGING)
