"""Sensors of the Radiator Sensors integration."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import RadiatorConfigEntry
from .const import (
    BATTERY_LEVELS,
    KEY_BATTERY,
    KEY_BATTERY_LEVEL,
    SIDE_INLET,
    SIDE_OUTLET,
    SIDES,
)
from .entity import BoardsEntity, GroupEntity, RadiatorEntity, SiteEntity
from .hub import REMOVED, RadiatorHub, group_deltas


async def async_setup_entry(
    hass: HomeAssistant,
    entry: RadiatorConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of one site; radiators are added as they appear."""
    hub = entry.runtime_data
    known: set[int] = set()
    # Battery sensors are made when a board behind the device first reports
    # the value (sensor firmware 1.12.0), so a site without such boards gets none.
    known_batteries: set[tuple[int | str, str]] = set()

    @callback
    def radiator_changed(number: int, kind: str) -> None:
        if kind == REMOVED:
            known.discard(number)
            known_batteries.discard((number, KEY_BATTERY))
            known_batteries.discard((number, KEY_BATTERY_LEVEL))
            return
        if number in known:
            return
        known.add(number)
        async_add_entities(
            [
                RadiatorTemperature(hub, number, SIDE_INLET),
                RadiatorTemperature(hub, number, SIDE_OUTLET),
                RadiatorDifference(hub, number),
                RadiatorProbe(hub, number, SIDE_INLET),
                RadiatorProbe(hub, number, SIDE_OUTLET),
            ]
        )

    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_radiators, radiator_changed)
    )
    async_add_entities(
        [
            SiteSensor(hub, "probes_found"),
            SiteSensor(hub, "probes_unmapped"),
            SiteSensor(hub, "radiators_complete"),
            SiteSensor(hub, "boards_on_battery"),
            SiteSensor(hub, "boards_battery_low"),
        ]
    )
    for number in sorted(hub.radiators):
        radiator_changed(number, "added")

    # Heat pump, manifold and floor loops: a sensor only for a place that has
    # a probe, so a site with radiators only gets nothing.
    known_places: set[tuple[str, str]] = set()

    @callback
    def places_changed() -> None:
        new: list[SensorEntity] = []
        for group, key in sorted(hub.place_keys() - known_places):
            known_places.add((group, key))
            if key in group_deltas(group):
                new.append(GroupDifference(hub, group, key))
            else:
                new.append(GroupTemperature(hub, group, key))
        if new:
            async_add_entities(new)

    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_places, places_changed)
    )
    places_changed()

    @callback
    def batteries_changed() -> None:
        new: list[SensorEntity] = []
        for target in hub.battery_targets():
            if (target, KEY_BATTERY) not in known_batteries and (
                hub.battery_pct(target) is not None
            ):
                known_batteries.add((target, KEY_BATTERY))
                new.append(
                    GroupBattery(hub, target)
                    if isinstance(target, str)
                    else RadiatorBattery(hub, target)
                )
            if (target, KEY_BATTERY_LEVEL) not in known_batteries and (
                hub.battery_level(target) is not None
            ):
                known_batteries.add((target, KEY_BATTERY_LEVEL))
                new.append(
                    GroupBatteryLevel(hub, target)
                    if isinstance(target, str)
                    else RadiatorBatteryLevel(hub, target)
                )
        if new:
            async_add_entities(new)

    entry.async_on_unload(
        async_dispatcher_connect(hass, hub.signal_site, batteries_changed)
    )
    batteries_changed()


class RadiatorTemperature(RadiatorEntity, SensorEntity):
    """Inlet or outlet temperature of a radiator."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, hub: RadiatorHub, number: int, side: str) -> None:
        super().__init__(hub, number, side)
        self._side = side

    @property
    def available(self) -> bool:
        """Return False when not mapped, the probe is offline or the board is."""
        return self._hub.side_value(self._number, self._side) is not None

    @property
    def native_value(self) -> float | None:
        """Return the temperature."""
        return self._hub.side_value(self._number, self._side)


class RadiatorDifference(RadiatorEntity, SensorEntity):
    """Inlet minus outlet temperature of a radiator."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE_DELTA
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, hub: RadiatorHub, number: int) -> None:
        super().__init__(hub, number, "delta")

    @property
    def native_value(self) -> float | None:
        """Return inlet minus outlet."""
        values = [self._hub.side_value(self._number, side) for side in SIDES]
        if values[0] is None or values[1] is None:
            return None
        return round(values[0] - values[1], 2)

    @property
    def available(self) -> bool:
        """Return False when either side is not available."""
        return self.native_value is not None


class GroupTemperature(GroupEntity, SensorEntity):
    """Temperature of a point of the heat pump, or of a side of a floor loop."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    @property
    def available(self) -> bool:
        """Return False when not mapped, the probe is offline or the board is."""
        return self.native_value is not None

    @property
    def native_value(self) -> float | None:
        """Return the temperature."""
        return self._hub.place_value(self._group, self._key)


class GroupDifference(GroupEntity, SensorEntity):
    """Supply minus return of the heat pump or the system, or of a floor loop."""

    _attr_device_class = SensorDeviceClass.TEMPERATURE_DELTA
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    @property
    def available(self) -> bool:
        """Return False when either side is not available."""
        return self.native_value is not None

    @property
    def native_value(self) -> float | None:
        """Return the difference."""
        return self._hub.delta_value(self._group, self._key)


class RadiatorProbe(RadiatorEntity, SensorEntity):
    """Hardware ID of the probe mapped to a side of a radiator."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, hub: RadiatorHub, number: int, side: str) -> None:
        super().__init__(hub, number, f"{side}_probe")
        self._side = side

    @property
    def native_value(self) -> str | None:
        """Return the probe ID."""
        probe = self._hub.probe_for(self._number, self._side)
        return probe.probe_id if probe else None


class SiteSensor(SiteEntity, SensorEntity):
    """Count on the device of the site."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int:
        """Return the count."""
        hub = self._hub
        if self._key == "probes_found":
            return len(hub.probes)
        if self._key == "probes_unmapped":
            return hub.probes_unmapped
        if self._key == "boards_on_battery":
            return hub.boards_on_battery
        if self._key == "boards_battery_low":
            return hub.boards_battery_low
        return hub.radiators_complete


class _Battery(BoardsEntity, SensorEntity):
    """Lowest battery percentage of the boards behind a device.

    Only a board with a Li-ion cell (an installer clamp) reports a percentage.
    """

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Return False when no board behind the device reports a percentage."""
        return self._hub.battery_pct(self._target) is not None

    @property
    def native_value(self) -> int | None:
        """Return the percentage."""
        return self._hub.battery_pct(self._target)


class _BatteryLevel(BoardsEntity, SensorEntity):
    """Worst battery level of the boards behind a device: empty, low, good, full."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(BATTERY_LEVELS)
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Return False when no board behind the device reports a level."""
        return self._hub.battery_level(self._target) is not None

    @property
    def native_value(self) -> str | None:
        """Return the level."""
        return self._hub.battery_level(self._target)


class RadiatorBattery(_Battery, RadiatorEntity):
    """Battery percentage on a radiator."""

    def __init__(self, hub: RadiatorHub, number: int) -> None:
        """Initialize."""
        RadiatorEntity.__init__(self, hub, number, KEY_BATTERY)


class GroupBattery(_Battery, GroupEntity):
    """Battery percentage on the heat pump, the manifold or a floor loop."""

    def __init__(self, hub: RadiatorHub, group: str) -> None:
        """Initialize."""
        GroupEntity.__init__(self, hub, group, KEY_BATTERY)


class RadiatorBatteryLevel(_BatteryLevel, RadiatorEntity):
    """Battery level on a radiator."""

    def __init__(self, hub: RadiatorHub, number: int) -> None:
        """Initialize."""
        RadiatorEntity.__init__(self, hub, number, KEY_BATTERY_LEVEL)


class GroupBatteryLevel(_BatteryLevel, GroupEntity):
    """Battery level on the heat pump, the manifold or a floor loop."""

    def __init__(self, hub: RadiatorHub, group: str) -> None:
        """Initialize."""
        GroupEntity.__init__(self, hub, group, KEY_BATTERY_LEVEL)
