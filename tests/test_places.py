"""Heat pump and floor heating measuring points: the two added forms of map."""

from __future__ import annotations

import json

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.radiator_sensors.const import DOMAIN
from custom_components.radiator_sensors.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.radiator_sensors.hub import read_map

from .conftest import (
    BASE,
    BOARD,
    LWT,
    PROBE_A,
    PROBE_B,
    PROBE_C,
    fire,
    fire_probe,
    published,
    settle,
)

STATE = f"tele/{BOARD}/STATE"


def entity_id_of(hass: HomeAssistant, unique_id: str, domain: str = "sensor") -> str | None:
    """Return the entity ID for a unique ID, None when there is no such entity."""
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


def state_of(hass: HomeAssistant, unique_id: str, domain: str = "sensor") -> str | None:
    """Return the state of the entity with this unique ID."""
    entity_id = entity_id_of(hass, unique_id, domain)
    assert entity_id, f"no entity {unique_id}"
    state = hass.states.get(entity_id)
    return state.state if state else None


def device_of(hass: HomeAssistant, identifier: str) -> dr.DeviceEntry | None:
    """Return the device with this identifier."""
    return dr.async_get(hass).async_get_device(identifiers={(DOMAIN, identifier)})


async def send_map(hass: HomeAssistant, probe_id: str, payload) -> None:
    """Deliver a map as the 7 inch HMI or another writer would."""
    fire(hass, f"{BASE}/probe/{probe_id}/map", payload)
    await hass.async_block_till_done()


def test_read_map_forms() -> None:
    """The three forms are read; everything else is not mapped."""
    nothing = (None, None, None, None)
    assert read_map('{"radiator":7,"side":"inlet"}') == (7, "inlet", None, None)
    assert read_map('{"plant":"hp_supply"}') == (None, None, "hp_supply", None)
    assert read_map('{"plant":"system_return"}') == (None, None, "system_return", None)
    assert read_map('{"floor":4,"side":"inlet"}') == (None, "inlet", None, 4)
    assert read_map('{"floor":0,"side":"outlet"}') == (None, "outlet", None, 0)
    assert read_map('{"floor":32,"side":"outlet"}') == (None, "outlet", None, 32)
    for payload in (
        "",
        "not json",
        "[1]",
        '{"plant":"boiler"}',  # unknown key
        '{"plant":7}',
        '{"plant":"HP_SUPPLY"}',
        '{"floor":-1,"side":"inlet"}',  # below 0
        '{"floor":33,"side":"inlet"}',  # above 32
        '{"floor":4}',  # no side
        '{"floor":4,"side":"left"}',
        '{"floor":4,"side":1}',
        '{"floor":"4","side":"inlet"}',
        '{"floor":4.5,"side":"inlet"}',
        '{"floor":true,"side":"inlet"}',
        '{"radiator":0,"side":"inlet"}',
        '{"radiator":7}',
        # The first form named decides; a broken radiator form is not rescued.
        '{"radiator":0,"side":"inlet","plant":"hp_supply"}',
    ):
        assert read_map(payload) == nothing, payload
    # A valid radiator form stays what it was, whatever else the message holds.
    assert read_map('{"radiator":2,"side":"outlet","plant":"hp_supply"}') == (
        2,
        "outlet",
        None,
        None,
    )


async def test_radiators_only_shows_nothing_new(hass: HomeAssistant, entry) -> None:
    """Without the new forms there are no new devices or entities."""
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"radiator": 1, "side": "inlet"})
    fire(hass, f"{BASE}/probe/{PROBE_B}/map", {"radiator": 1, "side": "outlet"})
    await hass.async_block_till_done()
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 4  # the site and three radiators
    for device in devices:
        for _, identifier in device.identifiers:
            assert identifier == "home" or identifier.startswith("home_radiator_")
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        assert "_plant_" not in entity.unique_id and "_floor_" not in entity.unique_id
    assert state_of(hass, "home_radiator_1_delta") == "6.44"


async def test_plant_point_and_difference(hass: HomeAssistant, entry) -> None:
    """A plant point gives a temperature on "Heat pump"; two give the difference."""
    assert device_of(hass, "home_plant") is None
    await send_map(hass, PROBE_A, {"plant": "hp_supply"})

    device = device_of(hass, "home_plant")
    assert device is not None and device.name == "Heat pump"
    site = device_of(hass, "home")
    assert site is not None and device.via_device_id == site.id
    assert state_of(hass, "home_plant_hp_supply") == "45.31"
    state = hass.states.get(entity_id_of(hass, "home_plant_hp_supply"))
    assert state.name == "Heat pump Heat pump supply temperature"
    assert state.attributes["device_class"] == "temperature"
    assert state.attributes["unit_of_measurement"] == "°C"
    assert state.attributes["state_class"] == "measurement"
    # Only what is mapped exists.
    assert entity_id_of(hass, "home_plant_hp_return") is None
    assert entity_id_of(hass, "home_plant_hp_delta") is None
    assert entity_id_of(hass, "home_plant_system_delta") is None
    assert state_of(hass, "home_probes_unmapped") == "1"

    await send_map(hass, PROBE_B, {"plant": "hp_return"})
    assert state_of(hass, "home_plant_hp_return") == "38.87"
    assert state_of(hass, "home_plant_hp_delta") == "6.44"
    assert entity_id_of(hass, "home_plant_system_delta") is None
    assert state_of(hass, "home_probes_unmapped") == "0"

    fire(hass, f"{BASE}/probe/{PROBE_A}/temperature", "46.00")
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_hp_supply") == "46.0"
    assert state_of(hass, "home_plant_hp_delta") == "7.13"
    delta = hass.states.get(entity_id_of(hass, "home_plant_hp_delta"))
    assert delta.attributes["device_class"] == "temperature_delta"
    # No radiator was touched.
    assert state_of(hass, "home_radiator_1_inlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiators_complete") == "0"


async def test_system_difference(hass: HomeAssistant, entry) -> None:
    """System supply minus system return, apart from the heat pump's own."""
    await send_map(hass, PROBE_A, {"plant": "system_supply"})
    await send_map(hass, PROBE_B, {"plant": "system_return"})
    assert state_of(hass, "home_plant_system_delta") == "6.44"
    assert entity_id_of(hass, "home_plant_hp_delta") is None


async def test_manifold_and_floor_loop(hass: HomeAssistant, entry) -> None:
    """Loop 0 is the manifold; a loop from 1 is a device of its own."""
    await send_map(hass, PROBE_B, {"floor": 0, "side": "outlet"})
    manifold = device_of(hass, "home_floor_0")
    assert manifold is not None and manifold.name == "Floor heating manifold"
    assert state_of(hass, "home_floor_0_outlet") == "38.87"
    state = hass.states.get(entity_id_of(hass, "home_floor_0_outlet"))
    assert state.name == "Floor heating manifold Return temperature"
    assert entity_id_of(hass, "home_floor_0_inlet") is None
    assert entity_id_of(hass, "home_floor_0_delta") is None

    await send_map(hass, PROBE_A, {"floor": 4, "side": "inlet"})
    loop = device_of(hass, "home_floor_4")
    assert loop is not None and loop.name == "Floor loop 4"
    assert state_of(hass, "home_floor_4_inlet") == "45.31"
    state = hass.states.get(entity_id_of(hass, "home_floor_4_inlet"))
    assert state.name == "Floor loop 4 Inlet temperature"
    assert entity_id_of(hass, "home_floor_4_delta") is None
    assert device_of(hass, "home_floor_1") is None
    assert state_of(hass, "home_probes_unmapped") == "0"

    fire_probe(hass, PROBE_C, "40.00")
    await send_map(hass, PROBE_C, {"floor": 4, "side": "outlet"})
    assert state_of(hass, "home_floor_4_outlet") == "40.0"
    assert state_of(hass, "home_floor_4_delta") == "5.31"

    fire(hass, f"{BASE}/probe/{PROBE_C}/map", {"floor": 0, "side": "inlet"})
    await hass.async_block_till_done()
    assert state_of(hass, "home_floor_0_inlet") == "40.0"
    assert state_of(hass, "home_floor_0_delta") == "1.13"
    state = hass.states.get(entity_id_of(hass, "home_floor_0_inlet"))
    assert state.name == "Floor heating manifold Supply temperature"
    # The probe left loop 4.
    assert state_of(hass, "home_floor_4_outlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_floor_4_delta") == STATE_UNAVAILABLE


async def test_ignored_forms_stay_unmapped(hass: HomeAssistant, entry, caplog) -> None:
    """An unknown key, a loop out of range or a floor form without a side is ignored."""
    for payload in (
        {"plant": "boiler"},
        {"floor": -1, "side": "inlet"},
        {"floor": 33, "side": "inlet"},
        {"floor": 4},
        {"floor": 4, "side": "top"},
        "[]",
    ):
        await send_map(hass, PROBE_A, payload)
        assert state_of(hass, "home_probes_unmapped") == "2", payload
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 4
    assert "Traceback" not in caplog.text

    # A map that turns unreadable takes the place away again.
    await send_map(hass, PROBE_A, {"plant": "buffer_tank"})
    assert state_of(hass, "home_plant_buffer_tank") == "45.31"
    await send_map(hass, PROBE_A, {"plant": "boiler"})
    assert state_of(hass, "home_plant_buffer_tank") == STATE_UNAVAILABLE
    assert state_of(hass, "home_probes_unmapped") == "2"


async def test_later_probe_wins_a_place(hass: HomeAssistant, entry) -> None:
    """Two probes claiming one place: the one received later counts."""
    await send_map(hass, PROBE_A, {"plant": "buffer_in"})
    await send_map(hass, PROBE_B, {"plant": "buffer_in"})
    hub = entry.runtime_data
    assert state_of(hass, "home_plant_buffer_in") == "38.87"
    assert hub.place_probe("plant", "buffer_in").probe_id == PROBE_B
    assert hub.probes[PROBE_A].plant is None
    assert state_of(hass, "home_probes_unmapped") == "1"

    await send_map(hass, PROBE_A, {"floor": 2, "side": "inlet"})
    await send_map(hass, PROBE_B, {"floor": 2, "side": "inlet"})
    assert state_of(hass, "home_floor_2_inlet") == "38.87"
    assert hub.place_probe("floor_2", "inlet").probe_id == PROBE_B
    # The plant point lost its probe when B moved on.
    assert state_of(hass, "home_plant_buffer_in") == STATE_UNAVAILABLE

    # The same side of another loop, and of a radiator, is another place.
    await send_map(hass, PROBE_A, {"floor": 3, "side": "inlet"})
    assert state_of(hass, "home_floor_2_inlet") == "38.87"
    assert state_of(hass, "home_floor_3_inlet") == "45.31"
    fire_probe(hass, PROBE_C, "30.00")
    await send_map(hass, PROBE_C, {"radiator": 2, "side": "inlet"})
    assert state_of(hass, "home_floor_2_inlet") == "38.87"
    assert state_of(hass, "home_radiator_2_inlet") == "30.0"


async def test_place_cleared_and_mapped_again(hass: HomeAssistant, entry) -> None:
    """A cleared place is unavailable, as a radiator side is; it comes back."""
    await send_map(hass, PROBE_A, {"plant": "hp_supply"})
    await send_map(hass, PROBE_B, {"plant": "hp_return"})
    entity_id = entity_id_of(hass, "home_plant_hp_supply")

    await send_map(hass, PROBE_A, "")
    assert state_of(hass, "home_plant_hp_supply") == STATE_UNAVAILABLE
    assert state_of(hass, "home_plant_hp_delta") == STATE_UNAVAILABLE
    assert state_of(hass, "home_plant_hp_return") == "38.87"
    assert state_of(hass, "home_probes_unmapped") == "1"

    # Another probe takes the place: the same entity, so its history stays.
    fire_probe(hass, PROBE_C, "50.00")
    await send_map(hass, PROBE_C, {"plant": "hp_supply"})
    assert entity_id_of(hass, "home_plant_hp_supply") == entity_id
    assert state_of(hass, "home_plant_hp_supply") == "50.0"
    assert state_of(hass, "home_plant_hp_delta") == "11.13"


async def test_availability_follows_probe_and_board(hass: HomeAssistant, entry) -> None:
    """Offline probe, offline board: as for a radiator side."""
    await send_map(hass, PROBE_A, {"floor": 1, "side": "inlet"})
    await send_map(hass, PROBE_B, {"floor": 1, "side": "outlet"})
    fire(hass, f"{BASE}/probe/{PROBE_B}/status", "offline")
    await hass.async_block_till_done()
    assert state_of(hass, "home_floor_1_outlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_floor_1_delta") == STATE_UNAVAILABLE
    assert state_of(hass, "home_floor_1_inlet") == "45.31"
    fire(hass, f"{BASE}/probe/{PROBE_B}/status", "online")
    fire(hass, LWT, "Offline")
    await hass.async_block_till_done()
    assert state_of(hass, "home_floor_1_inlet") == STATE_UNAVAILABLE
    fire(hass, LWT, "Online")
    await hass.async_block_till_done()
    assert state_of(hass, "home_floor_1_delta") == "6.44"


async def test_silence_reaches_a_place(hass: HomeAssistant, entry, freezer) -> None:
    """A probe that has been silent too long makes its place unavailable."""
    from datetime import timedelta

    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from homeassistant.util import dt as dt_util

    await send_map(hass, PROBE_A, {"plant": "buffer_tank"})
    fire(hass, STATE, {"Board": BOARD, "TelePeriod": 30})
    fire(hass, f"{BASE}/probe/{PROBE_A}/temperature", "45.50")
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_buffer_tank") == "45.5"
    freezer.tick(timedelta(seconds=121))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_buffer_tank") == STATE_UNAVAILABLE
    fire(hass, f"{BASE}/probe/{PROBE_A}/temperature", "45.60")
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_buffer_tank") == "45.6"


async def test_board_power_on_the_new_devices(hass: HomeAssistant, entry) -> None:
    """On battery and Battery low follow the boards behind the device."""
    await send_map(hass, PROBE_A, {"plant": "hp_supply"})
    await send_map(hass, PROBE_B, {"floor": 0, "side": "inlet"})
    for device in ("home_plant", "home_floor_0"):
        assert state_of(hass, f"{device}_on_battery", "binary_sensor") == STATE_UNAVAILABLE
        assert state_of(hass, f"{device}_battery_low", "binary_sensor") == STATE_UNAVAILABLE
    assert entity_id_of(hass, "home_floor_4_on_battery", "binary_sensor") is None

    fire(hass, STATE, {"Board": BOARD, "Power": {"Usb": 0, "BatteryV": 3.05, "BatteryLow": 1}})
    await hass.async_block_till_done()
    for device in ("home_plant", "home_floor_0"):
        assert state_of(hass, f"{device}_on_battery", "binary_sensor") == "on"
        assert state_of(hass, f"{device}_battery_low", "binary_sensor") == "on"
    fire(hass, STATE, {"Board": BOARD, "Power": {"Usb": 1, "BatteryV": 3.3, "BatteryLow": 0}})
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_on_battery", "binary_sensor") == "off"
    assert state_of(hass, "home_plant_battery_low", "binary_sensor") == "off"

    # A message without Power (older firmware) leaves it as it is, no error.
    fire(hass, STATE, {"Board": BOARD, "UptimeSec": 5})
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_on_battery", "binary_sensor") == "off"
    await send_map(hass, PROBE_A, "")
    assert state_of(hass, "home_plant_on_battery", "binary_sensor") == STATE_UNAVAILABLE


async def test_service_map_plant_probe(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """The service writes the retained payload after clearing the holder."""
    await hass.services.async_call(
        DOMAIN,
        "map_plant_probe",
        {"probe_id": PROBE_A.lower(), "point": "hp_supply"},
        blocking=True,
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == ['{"plant": "hp_supply"}']
    assert json.loads(published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[0]) == {
        "plant": "hp_supply"
    }
    assert state_of(hass, "home_plant_hp_supply") == "45.31"

    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call(
        DOMAIN,
        "map_plant_probe",
        {"probe_id": PROBE_B, "point": "hp_supply", "site": "home"},
        blocking=True,
    )
    calls = [
        (call.args[0], call.args[1]) for call in mqtt_mock.async_publish.call_args_list
    ]
    assert calls == [
        (f"{BASE}/probe/{PROBE_A}/map", ""),
        (f"{BASE}/probe/{PROBE_B}/map", '{"plant": "hp_supply"}'),
    ]
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map")  # retained, QoS 1
    assert state_of(hass, "home_plant_hp_supply") == "38.87"

    # Mapping the same probe again clears nothing.
    mqtt_mock.async_publish.reset_mock()
    await hass.services.async_call(
        DOMAIN, "map_plant_probe", {"probe_id": PROBE_B, "point": "hp_supply"}, blocking=True
    )
    assert [call.args[1] for call in mqtt_mock.async_publish.call_args_list] == [
        '{"plant": "hp_supply"}'
    ]

    await hass.services.async_call(
        DOMAIN, "unmap_probe", {"probe_id": PROBE_B}, blocking=True
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map")[-1] == ""
    assert state_of(hass, "home_plant_hp_supply") == STATE_UNAVAILABLE
    assert state_of(hass, "home_probes_unmapped") == "2"


async def test_service_map_floor_probe(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """Loop 0 is the manifold; the holder of a side is cleared first."""
    await hass.services.async_call(
        DOMAIN,
        "map_floor_probe",
        {"probe_id": PROBE_A, "loop": 0, "side": "outlet"},
        blocking=True,
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == [
        '{"floor": 0, "side": "outlet"}'
    ]
    assert state_of(hass, "home_floor_0_outlet") == "45.31"

    await hass.services.async_call(
        DOMAIN,
        "map_floor_probe",
        {"probe_id": PROBE_B, "loop": 4, "side": "inlet"},
        blocking=True,
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map") == [
        '{"floor": 4, "side": "inlet"}'
    ]
    # Another loop: probe A was not cleared.
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[-1] != ""

    await hass.services.async_call(
        DOMAIN,
        "map_floor_probe",
        {"probe_id": PROBE_A, "loop": 4, "side": "inlet"},
        blocking=True,
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map")[-1] == ""
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[-1] == (
        '{"floor": 4, "side": "inlet"}'
    )
    assert state_of(hass, "home_floor_4_inlet") == "45.31"
    assert state_of(hass, "home_floor_0_outlet") == STATE_UNAVAILABLE


async def test_services_refuse_what_the_interface_does_not_know(
    hass: HomeAssistant, mqtt_mock, entry
) -> None:
    """An unknown point, a loop out of range and a wrong side are refused."""
    mqtt_mock.async_publish.reset_mock()
    for service, data in (
        ("map_plant_probe", {"probe_id": PROBE_A, "point": "boiler"}),
        ("map_plant_probe", {"probe_id": "nothex", "point": "hp_supply"}),
        ("map_floor_probe", {"probe_id": PROBE_A, "loop": 33, "side": "inlet"}),
        ("map_floor_probe", {"probe_id": PROBE_A, "loop": -1, "side": "inlet"}),
        ("map_floor_probe", {"probe_id": PROBE_A, "loop": 2, "side": "top"}),
        ("map_floor_probe", {"probe_id": PROBE_A, "loop": 2}),
    ):
        with pytest.raises(vol.Invalid):
            await hass.services.async_call(DOMAIN, service, data, blocking=True)
    mqtt_mock.async_publish.assert_not_called()


async def test_existing_service_still_wants_a_radiator(
    hass: HomeAssistant, mqtt_mock, entry
) -> None:
    """map_probe is what it was; a probe moves between the forms by one write."""
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "map_probe", {"probe_id": PROBE_A, "side": "inlet"}, blocking=True
        )
    await hass.services.async_call(
        DOMAIN, "map_plant_probe", {"probe_id": PROBE_A, "point": "buffer_out"}, blocking=True
    )
    await hass.services.async_call(
        DOMAIN,
        "map_probe",
        {"probe_id": PROBE_A, "radiator": 1, "side": "inlet"},
        blocking=True,
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == [
        '{"plant": "buffer_out"}',
        json.dumps({"radiator": 1, "side": "inlet"}),
    ]
    assert state_of(hass, "home_radiator_1_inlet") == "45.31"
    assert state_of(hass, "home_plant_buffer_out") == STATE_UNAVAILABLE


async def test_diagnostics_show_the_places(hass: HomeAssistant, entry) -> None:
    """A probe on a plant point or a floor loop is mapped in the diagnostics."""
    await send_map(hass, PROBE_A, {"plant": "hp_supply"})
    await send_map(hass, PROBE_B, {"floor": 4, "side": "outlet"})
    data = await async_get_config_entry_diagnostics(hass, entry)
    probes = {probe["probe_id"]: probe for probe in data["probes"]}
    assert probes[PROBE_A]["mapped"] is True and probes[PROBE_A]["plant"] == "hp_supply"
    assert probes[PROBE_A]["radiator"] is None and probes[PROBE_A]["floor"] is None
    assert probes[PROBE_B]["mapped"] is True and probes[PROBE_B]["floor"] == 4
    assert probes[PROBE_B]["side"] == "outlet" and probes[PROBE_B]["plant"] is None


async def test_start_removes_what_has_no_probe_any_more(
    hass: HomeAssistant, mqtt_mock, entry
) -> None:
    """After a restart, places cleared in the meantime are gone; the rest stays."""
    await send_map(hass, PROBE_A, {"plant": "hp_supply"})
    await send_map(hass, PROBE_B, {"plant": "hp_return"})
    fire_probe(hass, PROBE_C, "33.00")
    await send_map(hass, PROBE_C, {"floor": 4, "side": "inlet"})
    assert device_of(hass, "home_floor_4") is not None
    kept = entity_id_of(hass, "home_plant_hp_supply")

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # The broker delivers what it holds: B and C were cleared while off.
    fire(hass, f"{BASE}/radiator/1/config", {"name": "Radiator 1"})
    fire_probe(hass, PROBE_A, "45.31")
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"plant": "hp_supply"})
    fire_probe(hass, PROBE_B, "38.87")
    await settle(hass)

    assert entity_id_of(hass, "home_plant_hp_supply") == kept
    assert state_of(hass, "home_plant_hp_supply") == "45.31"
    assert entity_id_of(hass, "home_plant_hp_return") is None
    assert entity_id_of(hass, "home_plant_hp_delta") is None
    assert entity_id_of(hass, "home_plant_on_battery", "binary_sensor") is not None
    assert device_of(hass, "home_plant") is not None
    assert device_of(hass, "home_floor_4") is None
    assert entity_id_of(hass, "home_floor_4_inlet") is None
    assert entity_id_of(hass, "home_floor_4_on_battery", "binary_sensor") is None

    # It can come back.
    await send_map(hass, PROBE_B, {"floor": 4, "side": "inlet"})
    assert device_of(hass, "home_floor_4") is not None
    assert state_of(hass, "home_floor_4_inlet") == "38.87"


async def test_start_with_nothing_from_the_broker_removes_nothing(
    hass: HomeAssistant, mqtt_mock, entry
) -> None:
    """A start at which the broker delivers nothing leaves the new devices alone."""
    await send_map(hass, PROBE_A, {"plant": "hp_supply"})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert device_of(hass, "home_plant") is not None
    assert entity_id_of(hass, "home_plant_hp_supply") is not None


async def _menu(hass: HomeAssistant, entry: MockConfigEntry, choice: str) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert {"map_plant", "map_manifold", "map_floor_select", "map_select"} <= set(
        result["menu_options"]
    )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": choice}
    )


NONE7 = {
    "hp_supply": "none",
    "hp_return": "none",
    "buffer_in": "none",
    "buffer_out": "none",
    "buffer_tank": "none",
    "system_supply": "none",
    "system_return": "none",
}


async def test_options_map_the_heat_pump(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """The heat pump screen offers the seven points and publishes the choice."""
    result = await _menu(hass, entry, "map_plant")
    assert result["step_id"] == "map_plant"
    assert [str(key) for key in result["data_schema"].schema] == list(NONE7)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**NONE7, "hp_supply": PROBE_A, "buffer_tank": PROBE_A}
    )
    assert result["errors"] == {"base": "probe_twice"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**NONE7, "hp_supply": PROBE_A, "hp_return": PROBE_B}
    )
    assert result["type"] is FlowResultType.MENU
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == ['{"plant": "hp_supply"}']
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map") == ['{"plant": "hp_return"}']
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_hp_delta") == "6.44"

    # The screen shows where each probe is; move B, clear A.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "map_plant"}
    )
    schema = result["data_schema"].schema
    defaults = {str(key): key.default() for key in schema}
    assert defaults == {**NONE7, "hp_supply": PROBE_A, "hp_return": PROBE_B}
    labels = {
        option["value"]: option["label"] for option in schema["hp_supply"].config["options"]
    }
    assert "heat pump (hp_supply)" in labels[PROBE_A]
    mqtt_mock.async_publish.reset_mock()
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**NONE7, "system_return": PROBE_B}
    )
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == [""]
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map")[-1] == (
        '{"plant": "system_return"}'
    )
    hub = entry.runtime_data
    assert hub.place_probe("plant", "hp_supply") is None
    assert hub.place_probe("plant", "hp_return") is None
    assert hub.place_probe("plant", "system_return").probe_id == PROBE_B

    # Nothing changed: nothing is written.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "map_plant"}
    )
    mqtt_mock.async_publish.reset_mock()
    await hass.config_entries.options.async_configure(
        result["flow_id"], {**NONE7, "system_return": PROBE_B}
    )
    mqtt_mock.async_publish.assert_not_called()


async def test_options_map_manifold_and_loop(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """The manifold is loop 0; a loop is chosen by its number."""
    result = await _menu(hass, entry, "map_manifold")
    assert result["step_id"] == "map_manifold"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"inlet": PROBE_A, "outlet": PROBE_A}
    )
    assert result["errors"] == {"base": "probe_twice"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"inlet": PROBE_A, "outlet": "none"}
    )
    assert result["type"] is FlowResultType.MENU
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == [
        '{"floor": 0, "side": "inlet"}'
    ]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "map_floor_select"}
    )
    assert result["step_id"] == "map_floor_select"
    assert result["description_placeholders"] == {"loops": "—"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"loop": 4}
    )
    assert result["step_id"] == "map_floor"
    assert result["description_placeholders"] == {"number": "4"}
    labels = {
        option["value"]: option["label"]
        for option in result["data_schema"].schema["inlet"].config["options"]
    }
    assert "manifold (inlet)" in labels[PROBE_A]
    # Taking the manifold's probe for the loop moves it by one write.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"inlet": PROBE_B, "outlet": PROBE_A}
    )
    assert result["type"] is FlowResultType.MENU
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map") == [
        '{"floor": 4, "side": "inlet"}'
    ]
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[-1] == (
        '{"floor": 4, "side": "outlet"}'
    )
    await hass.async_block_till_done()
    assert state_of(hass, "home_floor_4_delta") == "-6.44"
    assert state_of(hass, "home_floor_0_inlet") == STATE_UNAVAILABLE

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "map_floor_select"}
    )
    assert result["description_placeholders"] == {"loops": "4"}


async def test_dutch_texts_match_the_english(hass: HomeAssistant) -> None:
    """Both languages hold the same keys."""
    from pathlib import Path

    folder = (
        Path(__file__).parent.parent / "custom_components" / "radiator_sensors" / "translations"
    )

    def keys(node, prefix="") -> set[str]:
        if not isinstance(node, dict):
            return {prefix}
        found: set[str] = set()
        for key, value in node.items():
            found |= keys(value, f"{prefix}/{key}")
        return found

    english = json.loads((folder / "en.json").read_text(encoding="utf-8"))
    dutch = json.loads((folder / "nl.json").read_text(encoding="utf-8"))
    assert keys(english) == keys(dutch)
    for key in ("heat_pump", "floor_manifold", "floor_loop"):
        assert english["device"][key]["name"] and dutch["device"][key]["name"]
