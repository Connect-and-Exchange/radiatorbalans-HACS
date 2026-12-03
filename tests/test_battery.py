"""Battery state of the boards (sensor firmware 1.12.0), shown per device.

The board reports, in the Power object of its state message, how full its cell
is and whether it charges. The integration shows the worst of the boards behind
a radiator, the heat pump, the manifold or a floor loop.
"""

from __future__ import annotations

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.radiator_sensors.const import DOMAIN
from custom_components.radiator_sensors.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import BASE, BOARD, LWT, PROBE_A, PROBE_B, fire, fire_probe

STATE = f"tele/{BOARD}/STATE"
BOARD_2 = "radsens_000002"
LWT_2 = f"tele/{BOARD_2}/LWT"
STATE_2 = f"tele/{BOARD_2}/STATE"


def entity_id_of(hass: HomeAssistant, unique_id: str, domain: str = "sensor") -> str | None:
    """Return the entity ID for a unique ID, None when there is no such entity."""
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


def state_of(hass: HomeAssistant, unique_id: str, domain: str = "sensor") -> str | None:
    """Return the state of the entity with this unique ID."""
    entity_id = entity_id_of(hass, unique_id, domain)
    assert entity_id, f"no entity {unique_id}"
    state = hass.states.get(entity_id)
    return state.state if state else None


def sensor_board(state: str = "discharging", level: str = "good", usb: int = 0, **more) -> dict:
    """Return the state message of a sensor board (LiFePO4 cell) on firmware 1.12.0."""
    power = {
        "Usb": usb,
        "BatteryV": 3.30,
        "BatteryLow": 0,
        "Cell": "lifepo4",
        "BatteryLevel": level,
        "BatteryState": state,
    }
    power.update(more)
    return {"Board": BOARD, "Power": power}


def clamp(pct: int, state: str = "discharging", level: str = "good") -> dict:
    """Return the state message of an installer clamp (Li-ion cell) on firmware 1.12.0."""
    return {
        "Board": BOARD_2,
        "Kind": "clamp",
        "Power": {
            "Usb": 1 if state in ("charging", "full") else 0,
            "BatteryV": 3.85,
            "BatteryLow": 0,
            "Cell": "liion",
            "BatteryPct": pct,
            "BatteryLevel": level,
            "BatteryState": state,
        },
    }


async def map_both(hass: HomeAssistant, number: int = 1) -> None:
    """Map probe A to the inlet and probe B to the outlet."""
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"radiator": number, "side": "inlet"})
    fire(hass, f"{BASE}/probe/{PROBE_B}/map", {"radiator": number, "side": "outlet"})
    await hass.async_block_till_done()


async def probe_b_on_a_clamp(hass: HomeAssistant) -> None:
    """Put probe B on a second board."""
    fire_probe(hass, PROBE_B, "38.87", board=BOARD_2)
    await hass.async_block_till_done()
    fire(hass, LWT_2, "Online")
    await hass.async_block_till_done()


async def test_older_firmware_gets_no_battery_entities(hass: HomeAssistant, entry) -> None:
    """A board that sends only Usb, BatteryV and BatteryLow adds nothing."""
    await map_both(hass)
    fire(hass, STATE, {"Board": BOARD, "Power": {"Usb": 1, "BatteryV": 3.31, "BatteryLow": 0}})
    await hass.async_block_till_done()
    assert entity_id_of(hass, "home_radiator_1_battery") is None
    assert entity_id_of(hass, "home_radiator_1_battery_level") is None
    assert entity_id_of(hass, "home_radiator_1_charging", "binary_sensor") is None
    # What existed keeps working.
    assert state_of(hass, "home_radiator_1_on_battery", "binary_sensor") == "off"


async def test_sensor_board_gives_level_and_charging(hass: HomeAssistant, entry) -> None:
    """A LiFePO4 board reports a level and a state, no percentage."""
    await map_both(hass)
    fire(hass, STATE, sensor_board("charging", "low", usb=1))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery_level") == "low"
    assert state_of(hass, "home_radiator_1_charging", "binary_sensor") == "on"
    assert entity_id_of(hass, "home_radiator_1_battery") is None
    # Only the radiator with a probe on that board gets them.
    assert entity_id_of(hass, "home_radiator_2_battery_level") is None

    level = hass.states.get(entity_id_of(hass, "home_radiator_1_battery_level"))
    assert level.attributes["options"] == ["empty", "low", "good", "full"]
    assert level.name == "Radiator 1 Battery level"
    charging = hass.states.get(entity_id_of(hass, "home_radiator_1_charging", "binary_sensor"))
    assert charging.attributes["device_class"] == "battery_charging"

    for state, expected in (("full", "off"), ("discharging", "off"), ("charging", "on")):
        fire(hass, STATE, sensor_board(state, "full", usb=1))
        await hass.async_block_till_done()
        assert state_of(hass, "home_radiator_1_charging", "binary_sensor") == expected
    assert state_of(hass, "home_radiator_1_battery_level") == "full"


async def test_clamp_gives_a_percentage(hass: HomeAssistant, entry) -> None:
    """A Li-ion board reports a percentage; the lowest behind the device shows."""
    await probe_b_on_a_clamp(hass)
    await map_both(hass)
    fire(hass, STATE_2, clamp(71))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery") == "71"
    battery = hass.states.get(entity_id_of(hass, "home_radiator_1_battery"))
    assert battery.attributes["device_class"] == "battery"
    assert battery.attributes["unit_of_measurement"] == "%"
    assert state_of(hass, "home_radiator_1_battery_level") == "good"
    assert state_of(hass, "home_radiator_1_charging", "binary_sensor") == STATE_UNKNOWN

    # The other board behind the radiator: its level counts when it is worse.
    fire(hass, STATE, sensor_board("discharging", "empty"))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery_level") == "empty"
    assert state_of(hass, "home_radiator_1_battery") == "71"
    assert state_of(hass, "home_radiator_1_charging", "binary_sensor") == "off"

    fire(hass, STATE_2, clamp(12, "charging", "low"))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery") == "12"
    assert state_of(hass, "home_radiator_1_charging", "binary_sensor") == "on"
    # A charging clamp is still not "on battery" (0.3.0).
    assert entry.runtime_data.boards_on_battery == 1  # the sensor board without USB


async def test_board_offline_makes_them_unavailable(hass: HomeAssistant, entry) -> None:
    """A board that is gone has no known battery state; the entities stay."""
    await map_both(hass)
    fire(hass, STATE, sensor_board("discharging", "good"))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery_level") == "good"
    fire(hass, LWT, "Offline")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery_level") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_charging", "binary_sensor") == STATE_UNAVAILABLE
    fire(hass, LWT, "Online")
    fire(hass, STATE, sensor_board("discharging", "low"))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery_level") == "low"


async def test_fields_are_read_one_by_one(hass: HomeAssistant, entry, caplog) -> None:
    """A field the integration cannot read is unknown; the rest still counts."""
    await map_both(hass)
    fire(hass, STATE, sensor_board("charging", "good", usb=1))
    await hass.async_block_till_done()
    for more in (
        {"BatteryLevel": "plenty"},
        {"BatteryLevel": 3},
        {"BatteryState": "unknown"},
        {"BatteryState": 1},
        {"BatteryPct": 140},
        {"BatteryPct": "71"},
        {"BatteryPct": True},
        {"Cell": "nimh"},
    ):
        fire(hass, STATE, sensor_board("charging", "good", usb=1, **more))
        await hass.async_block_till_done()
        # The three fields of firmware 1.5.0 are still taken.
        assert state_of(hass, "home_radiator_1_on_battery", "binary_sensor") == "off"
        assert entity_id_of(hass, "home_radiator_1_battery") is None
    hub = entry.runtime_data
    assert hub.power[LWT].cell is None and hub.power[LWT].level == "good"
    assert "Traceback" not in caplog.text

    # "unknown" as a state: not known, so unavailable rather than off.
    fire(hass, STATE, sensor_board("unknown", "good", usb=1))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_charging", "binary_sensor") == STATE_UNAVAILABLE
    # A percentage with decimals is rounded.
    fire(hass, STATE, sensor_board("full", "full", usb=1, BatteryPct=99.6))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_battery") == "100"


async def test_heat_pump_and_floor_devices(hass: HomeAssistant, entry) -> None:
    """The heat pump and a floor loop show the battery of the boards behind them."""
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"plant": "hp_supply"})
    fire(hass, f"{BASE}/probe/{PROBE_B}/map", {"floor": 3, "side": "inlet"})
    await hass.async_block_till_done()
    assert entity_id_of(hass, "home_plant_battery_level") is None
    fire(hass, STATE, sensor_board("discharging", "low", BatteryPct=40))
    await hass.async_block_till_done()
    for device in ("home_plant", "home_floor_3"):
        assert state_of(hass, f"{device}_battery_level") == "low"
        assert state_of(hass, f"{device}_battery") == "40"
        assert state_of(hass, f"{device}_charging", "binary_sensor") == "off"
    assert hass.states.get(entity_id_of(hass, "home_plant_battery_level")).name == (
        "Heat pump Battery level"
    )
    # The names of the entities that were there before.
    assert hass.states.get(entity_id_of(hass, "home_plant_on_battery", "binary_sensor")).name == (
        "Heat pump On battery"
    )
    assert hass.states.get(entity_id_of(hass, "home_floor_3_battery_low", "binary_sensor")).name == (
        "Floor loop 3 Battery low"
    )


async def test_removing_a_radiator_removes_them(hass: HomeAssistant, entry) -> None:
    """The battery entities go with the radiator and come back with it."""
    await map_both(hass, 2)
    fire(hass, STATE, sensor_board("charging", "good", usb=1, BatteryPct=55))
    await hass.async_block_till_done()
    keys = (("battery", "sensor"), ("battery_level", "sensor"), ("charging", "binary_sensor"))
    for key, domain in keys:
        assert entity_id_of(hass, f"home_radiator_2_{key}", domain) is not None
    fire(hass, f"{BASE}/radiator/2/config", "")
    await hass.async_block_till_done()
    for key, domain in keys:
        assert entity_id_of(hass, f"home_radiator_2_{key}", domain) is None
    fire(hass, f"{BASE}/radiator/2/config", {"name": "Bedroom"})
    fire(hass, STATE, sensor_board("full", "full", usb=1, BatteryPct=100))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_2_battery") == "100"
    assert state_of(hass, "home_radiator_2_charging", "binary_sensor") == "off"


async def test_start_keeps_the_battery_entities_of_a_group(hass: HomeAssistant, entry) -> None:
    """After a reload the entities of the heat pump are not cleared away."""
    from .conftest import settle

    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"plant": "hp_supply"})
    await hass.async_block_till_done()
    fire(hass, STATE, sensor_board("discharging", "good"))
    await hass.async_block_till_done()
    entity_id = entity_id_of(hass, "home_plant_battery_level")
    assert entity_id is not None

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    # The broker delivers its retained messages again; the state message is not retained.
    fire(hass, f"{BASE}/radiator/1/config", {"name": "Radiator 1"})
    fire_probe(hass, PROBE_A, "45.31")
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"plant": "hp_supply"})
    await settle(hass)
    assert entity_id_of(hass, "home_plant_battery_level") == entity_id
    fire(hass, LWT, "Online")
    fire(hass, STATE, sensor_board("discharging", "low"))
    await hass.async_block_till_done()
    assert state_of(hass, "home_plant_battery_level") == "low"


async def test_diagnostics_hold_the_battery_state(hass: HomeAssistant, entry) -> None:
    """The diagnostics show what each board reported."""
    fire(hass, STATE, sensor_board("charging", "low", usb=1))
    await hass.async_block_till_done()
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["board_power"][LWT] == {
        "usb": True,
        "battery_v": 3.3,
        "battery_low": False,
        "clamp": False,
        "pct": None,
        "level": "low",
        "state": "charging",
        "cell": "lifepo4",
    }
