"""Entities, mapping, services and diagnostics."""

from __future__ import annotations

import json

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.radiator_sensors.const import DOMAIN
from custom_components.radiator_sensors.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import BASE, BOARD, LWT, PROBE_A, PROBE_B, PROBE_C, fire, fire_probe, published


def state_of(hass: HomeAssistant, unique_id: str) -> str | None:
    """Return the state of the sensor with this unique ID."""
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    assert entity_id, f"no entity {unique_id}"
    state = hass.states.get(entity_id)
    return state.state if state else None


async def map_both(hass: HomeAssistant, number: int = 1) -> None:
    """Map probe A to the inlet and probe B to the outlet, as another writer would."""
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"radiator": number, "side": "inlet"})
    fire(hass, f"{BASE}/probe/{PROBE_B}/map", {"radiator": number, "side": "outlet"})
    await hass.async_block_till_done()


async def test_first_start_creates_the_radiators(
    hass: HomeAssistant, mqtt_mock, entry: MockConfigEntry
) -> None:
    """The radiators asked for at setup are stored on the broker, once."""
    for number in (1, 2, 3):
        assert published(mqtt_mock, f"{BASE}/radiator/{number}/config") == [
            json.dumps({"name": f"Radiator {number}"})
        ]
    assert published(mqtt_mock, f"{BASE}/radiator/4/config") == []
    assert entry.data["seeded"] is True
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 4  # the site and three radiators


async def test_unmapped_radiator_is_unavailable(hass: HomeAssistant, entry) -> None:
    """Without a mapping the radiator has no values."""
    assert state_of(hass, "home_radiator_1_inlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_outlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_delta") == STATE_UNAVAILABLE
    assert state_of(hass, "home_probes_found") == "2"
    assert state_of(hass, "home_probes_unmapped") == "2"
    assert state_of(hass, "home_radiators_complete") == "0"


async def test_mapping_from_outside_gives_values(hass: HomeAssistant, entry) -> None:
    """A map published by the HMI or by hand takes effect without a reload."""
    await map_both(hass)
    assert state_of(hass, "home_radiator_1_inlet") == "45.31"
    assert state_of(hass, "home_radiator_1_outlet") == "38.87"
    assert state_of(hass, "home_radiator_1_delta") == "6.44"
    assert state_of(hass, "home_probes_unmapped") == "0"
    assert state_of(hass, "home_radiators_complete") == "1"

    fire(hass, f"{BASE}/probe/{PROBE_A}/temperature", "46.00")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_inlet") == "46.0"
    assert state_of(hass, "home_radiator_1_delta") == "7.13"

    fire(hass, f"{BASE}/probe/{PROBE_A}/map", "")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_inlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_delta") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_outlet") == "38.87"


async def test_probe_offline(hass: HomeAssistant, entry) -> None:
    """A probe that stops answering makes its side and the difference unavailable."""
    await map_both(hass)
    fire(hass, f"{BASE}/probe/{PROBE_B}/status", "offline")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_outlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_delta") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_inlet") == "45.31"
    fire(hass, f"{BASE}/probe/{PROBE_B}/status", "online")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_outlet") == "38.87"


async def test_board_offline(hass: HomeAssistant, entry) -> None:
    """A board that disappears makes all its probes unavailable."""
    await map_both(hass)
    fire(hass, LWT, "Offline")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_inlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_outlet") == STATE_UNAVAILABLE
    fire(hass, LWT, "Online")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_inlet") == "45.31"


async def test_map_to_unknown_radiator_is_ignored(hass: HomeAssistant, entry) -> None:
    """A map that names a radiator without a config counts as not mapped."""
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"radiator": 9, "side": "inlet"})
    fire(hass, f"{BASE}/probe/{PROBE_B}/map", "not json")
    await hass.async_block_till_done()
    assert state_of(hass, "home_probes_unmapped") == "2"


async def test_service_map_probe_and_one_probe_per_side(
    hass: HomeAssistant, mqtt_mock, entry
) -> None:
    """Mapping publishes a retained map and clears the probe that held the side."""
    await hass.services.async_call(
        DOMAIN,
        "map_probe",
        {"probe_id": PROBE_A.lower(), "radiator": 1, "side": "inlet"},
        blocking=True,
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == [
        json.dumps({"radiator": 1, "side": "inlet"})
    ]
    assert state_of(hass, "home_radiator_1_inlet") == "45.31"

    # Replacing the probe keeps the entity and clears the old probe's map.
    fire_probe(hass, PROBE_C, "44.00")
    await hass.services.async_call(
        DOMAIN,
        "map_probe",
        {"probe_id": PROBE_C, "radiator": 1, "side": "inlet"},
        blocking=True,
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[-1] == ""
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_C}/map") == [
        json.dumps({"radiator": 1, "side": "inlet"})
    ]
    assert state_of(hass, "home_radiator_1_inlet") == "44.0"
    assert state_of(hass, "home_probes_unmapped") == "2"

    await hass.services.async_call(
        DOMAIN, "unmap_probe", {"probe_id": PROBE_C}, blocking=True
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_C}/map")[-1] == ""
    assert state_of(hass, "home_radiator_1_inlet") == STATE_UNAVAILABLE


async def test_service_errors(hass: HomeAssistant, entry) -> None:
    """The services refuse a radiator that does not exist and an unknown site."""
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "map_probe",
            {"probe_id": PROBE_A, "radiator": 9, "side": "inlet"},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "unmap_probe",
            {"probe_id": PROBE_A, "site": "elsewhere"},
            blocking=True,
        )


async def test_radiator_renamed_and_removed_from_outside(
    hass: HomeAssistant, entry
) -> None:
    """The device follows the radiator's config on the broker."""
    registry = dr.async_get(hass)
    identifier = {(DOMAIN, "home_radiator_2")}
    fire(hass, f"{BASE}/radiator/2/config", {"name": "Bedroom 1", "floor": 1})
    await hass.async_block_till_done()
    device = registry.async_get_device(identifiers=identifier)
    assert device is not None and device.name == "Bedroom 1"

    fire(hass, f"{BASE}/radiator/2/config", "")
    await hass.async_block_till_done()
    assert registry.async_get_device(identifiers=identifier) is None
    assert (
        er.async_get(hass).async_get_entity_id("sensor", DOMAIN, "home_radiator_2_inlet")
        is None
    )

    # It can come back.
    fire(hass, f"{BASE}/radiator/2/config", {"name": "Bedroom 1"})
    await hass.async_block_till_done()
    assert registry.async_get_device(identifiers=identifier) is not None
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE


async def test_reload_keeps_radiators_and_does_not_seed_again(
    hass: HomeAssistant, mqtt_mock, entry
) -> None:
    """After a reload nothing is created anew."""
    from .conftest import settle

    mqtt_mock.async_publish.reset_mock()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # The broker delivers its retained messages again.
    for number in (1, 3):
        fire(hass, f"{BASE}/radiator/{number}/config", {"name": f"Radiator {number}"})
    await settle(hass)
    mqtt_mock.async_publish.assert_not_called()
    registry = dr.async_get(hass)
    assert registry.async_get_device(identifiers={(DOMAIN, "home_radiator_1")})
    # Radiator 2 was removed on the broker while the integration was off.
    assert registry.async_get_device(identifiers={(DOMAIN, "home_radiator_2")}) is None


async def test_diagnostics(hass: HomeAssistant, entry) -> None:
    """The diagnostics hold probes, mapping and radiators."""
    await map_both(hass)
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert [radiator["number"] for radiator in data["radiators"]] == [1, 2, 3]
    probes = {probe["probe_id"]: probe for probe in data["probes"]}
    assert probes[PROBE_A]["radiator"] == 1 and probes[PROBE_A]["side"] == "inlet"
    assert probes[PROBE_A]["board"] == BOARD and probes[PROBE_A]["available"] is True
    assert data["boards"] == {LWT: "Online"}


async def test_nothing_from_the_broker_removes_nothing(
    hass: HomeAssistant, mqtt_mock, entry
) -> None:
    """A start at which the broker delivers nothing leaves the devices alone."""
    from .conftest import settle

    mqtt_mock.async_publish.reset_mock()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    mqtt_mock.async_publish.assert_not_called()
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 4


async def test_map_before_radiator_config(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """Retained messages may arrive in any order."""
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"radiator": 7, "side": "inlet"})
    await hass.async_block_till_done()
    assert state_of(hass, "home_probes_unmapped") == "2"
    fire(hass, f"{BASE}/radiator/7/config", {"name": "Bathroom", "floor": 2})
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_7_inlet") == "45.31"
    assert state_of(hass, "home_probes_unmapped") == "1"
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "home_radiator_7")})
    assert device is not None and device.name == "Bathroom"


# ---------------------------------------------------------------- board power

STATE = f"tele/{BOARD}/STATE"
BOARD_2 = "radsens_000002"
LWT_2 = f"tele/{BOARD_2}/LWT"
STATE_2 = f"tele/{BOARD_2}/STATE"


def binary_state_of(hass: HomeAssistant, unique_id: str) -> str | None:
    """Return the state of the binary sensor with this unique ID."""
    entity_id = er.async_get(hass).async_get_entity_id("binary_sensor", DOMAIN, unique_id)
    assert entity_id, f"no entity {unique_id}"
    state = hass.states.get(entity_id)
    return state.state if state else None


def power(usb: int, volts: float = 3.31, low: int = 0) -> dict:
    """Return a board state message as firmware 1.5.0 sends it."""
    return {
        "Board": BOARD,
        "UptimeSec": 120,
        "Power": {"Usb": usb, "BatteryV": volts, "BatteryLow": low},
    }


async def test_board_power_reaches_the_radiator(hass: HomeAssistant, entry) -> None:
    """A board on battery shows on the radiator with a probe on it, and in the counts."""
    await map_both(hass)
    assert binary_state_of(hass, "home_radiator_1_on_battery") == STATE_UNAVAILABLE
    assert binary_state_of(hass, "home_radiator_1_battery_low") == STATE_UNAVAILABLE
    assert state_of(hass, "home_boards_on_battery") == "0"

    fire(hass, STATE, power(0, 3.05, 1))
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_1_on_battery") == "on"
    assert binary_state_of(hass, "home_radiator_1_battery_low") == "on"
    assert state_of(hass, "home_boards_on_battery") == "1"
    assert state_of(hass, "home_boards_battery_low") == "1"
    # A radiator without a probe on that board is not touched.
    assert binary_state_of(hass, "home_radiator_2_on_battery") == STATE_UNAVAILABLE


async def test_board_power_follows_without_reload(hass: HomeAssistant, entry) -> None:
    """USB present, gone and back again follows in the entities."""
    await map_both(hass)
    for usb, expected, count in ((1, "off", "0"), (0, "on", "1"), (1, "off", "0")):
        fire(hass, STATE, power(usb))
        await hass.async_block_till_done()
        assert binary_state_of(hass, "home_radiator_1_on_battery") == expected
        assert binary_state_of(hass, "home_radiator_1_battery_low") == "off"
        assert state_of(hass, "home_boards_on_battery") == count


async def test_board_power_with_two_boards(hass: HomeAssistant, entry) -> None:
    """Either board on battery is enough; good plus unknown is unknown."""
    fire_probe(hass, PROBE_B, "38.87", board=BOARD_2)
    await hass.async_block_till_done()
    fire(hass, LWT_2, "Online")
    await map_both(hass)

    fire(hass, STATE, power(1))
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_1_on_battery") == "unknown"

    fire(hass, STATE_2, power(0))
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_1_on_battery") == "on"
    assert state_of(hass, "home_boards_on_battery") == "1"

    fire(hass, STATE_2, power(1))
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_1_on_battery") == "off"

    # One board in trouble shows even when the other is unknown.
    fire(hass, LWT_2, "Offline")
    fire(hass, STATE, power(0))
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_1_on_battery") == "on"


async def test_state_without_power_changes_nothing(hass: HomeAssistant, entry) -> None:
    """Firmware 1.4.0 sends no Power object: unavailable, counts 0."""
    await map_both(hass)
    fire(hass, STATE, {"Board": BOARD, "UptimeSec": 120, "Wifi": {"RSSI": -60}})
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_1_on_battery") == STATE_UNAVAILABLE
    assert state_of(hass, "home_boards_on_battery") == "0"
    assert state_of(hass, "home_boards_battery_low") == "0"


async def test_board_offline_forgets_its_power(hass: HomeAssistant, entry) -> None:
    """A board that is gone has no known power."""
    await map_both(hass)
    fire(hass, STATE, power(0))
    await hass.async_block_till_done()
    assert state_of(hass, "home_boards_on_battery") == "1"
    fire(hass, LWT, "Offline")
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_1_on_battery") == STATE_UNAVAILABLE
    assert state_of(hass, "home_boards_on_battery") == "0"


async def test_malformed_state_changes_nothing(hass: HomeAssistant, entry, caplog) -> None:
    """Messages that cannot be read are ignored without an error."""
    await map_both(hass)
    fire(hass, STATE, power(1))
    await hass.async_block_till_done()
    for payload in (
        "not json",
        "[1, 2]",
        '{"Power": 5}',
        '{"Power": {"Usb": 2, "BatteryV": 3.3, "BatteryLow": 0}}',
        '{"Power": {"Usb": 0, "BatteryV": "3.3", "BatteryLow": 0}}',
        '{"Power": {"Usb": 0, "BatteryV": 3.3}}',
        "",
    ):
        fire(hass, STATE, payload)
        await hass.async_block_till_done()
        assert binary_state_of(hass, "home_radiator_1_on_battery") == "off"
    assert "Traceback" not in caplog.text


async def test_lwt_topic_of_another_shape_gives_no_state_topic(
    hass: HomeAssistant, entry
) -> None:
    """Without a topic ending in /LWT the board's power stays unknown."""
    from custom_components.radiator_sensors.hub import state_topic_for

    assert state_topic_for("tele/radsens_CEB394/LWT") == "tele/radsens_CEB394/STATE"
    assert state_topic_for("site/a/b/radsens_CEB394/tele/LWT") == "site/a/b/radsens_CEB394/tele/STATE"
    assert state_topic_for("tele/odd/status") is None
    assert state_topic_for("tele/odd/lwt") is None

    fire(
        hass,
        f"{BASE}/probe/{PROBE_C}/info",
        {"id": PROBE_C, "board": "odd", "lwt": "tele/odd/status"},
    )
    fire(hass, f"{BASE}/probe/{PROBE_C}/temperature", "30.00")
    fire(hass, f"{BASE}/probe/{PROBE_C}/map", {"radiator": 2, "side": "inlet"})
    await hass.async_block_till_done()
    fire(hass, "tele/odd/STATE", power(0))
    await hass.async_block_till_done()
    assert entry.runtime_data.power == {}
    assert binary_state_of(hass, "home_radiator_2_on_battery") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_2_inlet") == "30.0"


async def test_removing_a_radiator_removes_its_binary_sensors(
    hass: HomeAssistant, entry
) -> None:
    """The board power entities go with the radiator."""
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("binary_sensor", DOMAIN, "home_radiator_2_on_battery")
    fire(hass, f"{BASE}/radiator/2/config", "")
    await hass.async_block_till_done()
    for key in ("on_battery", "battery_low"):
        assert (
            registry.async_get_entity_id("binary_sensor", DOMAIN, f"home_radiator_2_{key}")
            is None
        )


async def test_diagnostics_hold_board_power(hass: HomeAssistant, entry) -> None:
    """The diagnostics show what each board reported."""
    fire(hass, STATE, power(0, 3.2, 0))
    await hass.async_block_till_done()
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["boards"] == {LWT: "Online"}
    assert data["board_power"] == {
        LWT: {
            "usb": False,
            "battery_v": 3.2,
            "battery_low": False,
            "clamp": False,
            "pct": None,
            "level": None,
            "state": None,
            "cell": None,
        }
    }
