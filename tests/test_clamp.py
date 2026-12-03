"""Installer clamp (sensor firmware 1.7.0 and 1.8.0): silence and board power.

A clamp sleeps between readings and leaves the broker properly, so its LWT
stays Online also when it is dead. The integration notices it by silence: no
new temperature for three intervals plus 15 s, at least 120 s.
"""

from __future__ import annotations

from datetime import timedelta

from pytest_homeassistant_custom_component.common import (
    async_fire_mqtt_message,
    async_fire_time_changed,
)

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from custom_components.radiator_sensors.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.radiator_sensors.hub import silence_seconds

from .conftest import BASE, BOARD, LWT, PROBE_A, PROBE_B, PROBE_C, fire
from .test_radiators import binary_state_of, map_both, state_of

STATE = f"tele/{BOARD}/STATE"
CLAMP = "radsens_C1A3B5"
CLAMP_LWT = f"tele/{CLAMP}/LWT"
CLAMP_STATE = f"tele/{CLAMP}/STATE"


async def later(hass: HomeAssistant, freezer, seconds: float) -> None:
    """Let this many more seconds pass, on the clock and for the timers."""
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def clamp_state(interval: int = 10, volts: float = 3.9, low: int = 0) -> dict:
    """Return the state message of an installer clamp (firmware 1.7.0)."""
    return {
        "Board": CLAMP,
        "TelePeriod": interval,
        "Kind": "clamp",
        "Sleep": 1,
        "Power": {"Usb": 0, "BatteryV": volts, "BatteryLow": low},
    }


def info(probe_id: str, board: str, interval: int | None = None) -> dict:
    """Return a probe's info; with an interval as firmware 1.8.0 sends it."""
    data = {"id": probe_id, "board": board, "site": "home", "lwt": f"tele/{board}/LWT"}
    if interval is not None:
        data["interval"] = interval
    return data


async def clamp_probe(hass: HomeAssistant, interval: int | None = None) -> None:
    """Put probe C on a clamp and map it to the inlet of radiator 2."""
    fire(hass, f"{BASE}/probe/{PROBE_C}/info", info(PROBE_C, CLAMP, interval))
    fire(hass, f"{BASE}/probe/{PROBE_C}/status", "online")
    fire(hass, f"{BASE}/probe/{PROBE_C}/temperature", "41.00")
    fire(hass, f"{BASE}/probe/{PROBE_C}/map", {"radiator": 2, "side": "inlet"})
    await hass.async_block_till_done()
    fire(hass, CLAMP_LWT, "Online")
    await hass.async_block_till_done()


def test_silence_seconds() -> None:
    """Three intervals plus 15 s, never less than 120 s: the HMI's numbers."""
    assert silence_seconds(5) == 120
    assert silence_seconds(10) == 120
    assert silence_seconds(30) == 120
    assert silence_seconds(35) == 120
    assert silence_seconds(36) == 123
    assert silence_seconds(60) == 195
    assert silence_seconds(300) == 915
    assert silence_seconds(3600) == 10815


async def test_silent_clamp_becomes_unavailable(hass: HomeAssistant, freezer, entry) -> None:
    """LWT stays Online, yet a clamp that stops sending loses its values."""
    await clamp_probe(hass)
    fire(hass, CLAMP_STATE, clamp_state(10))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_2_inlet") == "41.0"

    await later(hass, freezer, 119)
    assert state_of(hass, "home_radiator_2_inlet") == "41.0"
    await later(hass, freezer, 2)
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE
    data = await async_get_config_entry_diagnostics(hass, entry)
    probes = {probe["probe_id"]: probe for probe in data["probes"]}
    assert probes[PROBE_C]["silent"] is True and probes[PROBE_C]["available"] is False
    assert data["boards"][CLAMP_LWT] == "Online"
    assert data["board_interval"] == {CLAMP_LWT: 10}

    # The next reading brings it back.
    fire(hass, f"{BASE}/probe/{PROBE_C}/temperature", "42.50")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_2_inlet") == "42.5"


async def test_readings_keep_a_clamp_available(hass: HomeAssistant, freezer, entry) -> None:
    """Each temperature starts the silence time again."""
    await clamp_probe(hass)
    fire(hass, CLAMP_STATE, clamp_state(10))
    await hass.async_block_till_done()
    hub = entry.runtime_data
    first = hub._heard[PROBE_C]
    fire(hass, f"{BASE}/probe/{PROBE_C}/temperature", "41.50")
    await hass.async_block_till_done()
    assert hub._heard[PROBE_C] >= first
    assert PROBE_C in hub._silence_timers
    await later(hass, freezer, 60)
    assert state_of(hass, "home_radiator_2_inlet") == "41.5"


async def test_interval_from_info_alone(hass: HomeAssistant, freezer, entry) -> None:
    """Firmware 1.8.0: the retained info names the interval, no state message needed."""
    await clamp_probe(hass, interval=60)
    assert entry.runtime_data.interval == {CLAMP_LWT: 60}
    await later(hass, freezer, 190)
    assert state_of(hass, "home_radiator_2_inlet") == "41.0"
    await later(hass, freezer, 6)
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE


async def test_long_interval_gets_a_long_silence_time(hass: HomeAssistant, freezer, entry) -> None:
    """A board on 300 s is not taken for dead after 120 s."""
    await clamp_probe(hass)
    fire(hass, CLAMP_STATE, clamp_state(300))
    await hass.async_block_till_done()
    await later(hass, freezer, 900)
    assert state_of(hass, "home_radiator_2_inlet") == "41.0"
    await later(hass, freezer, 16)
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE


async def test_changed_interval_moves_the_timer(hass: HomeAssistant, freezer, entry) -> None:
    """A new interval in the state message counts from the last temperature."""
    await clamp_probe(hass)
    fire(hass, CLAMP_STATE, clamp_state(300))
    await hass.async_block_till_done()
    fire(hass, CLAMP_STATE, clamp_state(10))
    await hass.async_block_till_done()
    await later(hass, freezer, 121)
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE
    # A longer interval learned afterwards gives the value back for the rest.
    fire(hass, CLAMP_STATE, clamp_state(300))
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_2_inlet") == "41.0"


async def test_older_firmware_keeps_todays_behaviour(hass: HomeAssistant, freezer, entry) -> None:
    """No interval in info and none in a state message: LWT and status decide, for ever."""
    await map_both(hass)
    # A state message as firmware before 1.3.0 might send it, without TelePeriod.
    fire(hass, STATE, {"Board": BOARD, "UptimeSec": 120})
    await hass.async_block_till_done()
    hub = entry.runtime_data
    assert hub.interval == {}
    assert hub._silence_timers == {}
    await later(hass, freezer, 100000)
    assert state_of(hass, "home_radiator_1_inlet") == "45.31"
    assert state_of(hass, "home_radiator_1_outlet") == "38.87"
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert all(probe["silent"] is False for probe in data["probes"])
    assert data["board_interval"] == {}


async def test_interval_that_cannot_be_read_is_ignored(hass: HomeAssistant, freezer, entry) -> None:
    """A wrong TelePeriod or interval leaves the board without a silence time."""
    await map_both(hass)
    hub = entry.runtime_data
    for value in (0, -5, 3601, 30.5, "30", True, None, [30]):
        fire(hass, STATE, {"Board": BOARD, "TelePeriod": value})
        fire(hass, f"{BASE}/probe/{PROBE_A}/info", info(PROBE_A, BOARD) | {"interval": value})
        await hass.async_block_till_done()
        assert hub.interval == {}, value
    # An info without the field does not take away what the state message said.
    fire(hass, STATE, {"Board": BOARD, "TelePeriod": 30})
    await hass.async_block_till_done()
    fire(hass, f"{BASE}/probe/{PROBE_A}/info", info(PROBE_A, BOARD))
    await hass.async_block_till_done()
    assert hub.interval == {LWT: 30}


async def test_fixed_board_with_interval_and_one_dead_probe(hass: HomeAssistant, freezer, entry) -> None:
    """The rule is per probe: the probe that still sends stays, the other goes."""
    await map_both(hass)
    fire(hass, STATE, {"Board": BOARD, "TelePeriod": 30})
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_delta") == "6.44"
    await later(hass, freezer, 121)
    assert state_of(hass, "home_radiator_1_inlet") == STATE_UNAVAILABLE
    fire(hass, f"{BASE}/probe/{PROBE_A}/temperature", "45.31")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_1_inlet") == "45.31"
    assert state_of(hass, "home_radiator_1_outlet") == STATE_UNAVAILABLE
    assert state_of(hass, "home_radiator_1_delta") == STATE_UNAVAILABLE


async def test_retained_copy_does_not_count_as_a_reading(hass: HomeAssistant, freezer, entry) -> None:
    """When the broker sends its retained copy again, a dead clamp stays dead."""
    await clamp_probe(hass, interval=10)
    await later(hass, freezer, 121)
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE
    async_fire_mqtt_message(hass, f"{BASE}/probe/{PROBE_C}/temperature", "41.00", retain=True)
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE
    async_fire_mqtt_message(hass, f"{BASE}/probe/{PROBE_C}/temperature", "41.00")
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_2_inlet") == "41.0"


async def test_first_retained_value_counts_from_its_arrival(hass: HomeAssistant, freezer, entry) -> None:
    """After a start the retained value shows, and goes when nothing follows."""
    async_fire_mqtt_message(
        hass, f"{BASE}/probe/{PROBE_C}/temperature", "41.00", retain=True
    )
    fire(hass, f"{BASE}/probe/{PROBE_C}/info", info(PROBE_C, CLAMP, 10))
    fire(hass, f"{BASE}/probe/{PROBE_C}/map", {"radiator": 2, "side": "inlet"})
    await hass.async_block_till_done()
    assert state_of(hass, "home_radiator_2_inlet") == "41.0"
    await later(hass, freezer, 121)
    assert state_of(hass, "home_radiator_2_inlet") == STATE_UNAVAILABLE


async def test_removed_probe_drops_its_timer(hass: HomeAssistant, freezer, entry) -> None:
    """A probe taken off the broker leaves no timer behind."""
    await clamp_probe(hass, interval=10)
    hub = entry.runtime_data
    assert PROBE_C in hub._silence_timers
    for leaf in ("temperature", "status", "info", "map"):
        fire(hass, f"{BASE}/probe/{PROBE_C}/{leaf}", "")
    await hass.async_block_till_done()
    assert PROBE_C not in hub.probes
    assert PROBE_C not in hub._silence_timers and PROBE_C not in hub._heard
    await later(hass, freezer, 200)


async def test_unload_cancels_the_timers(hass: HomeAssistant, freezer, entry) -> None:
    """Unloading the entry leaves no timer."""
    await clamp_probe(hass, interval=10)
    hub = entry.runtime_data
    assert hub._silence_timers
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hub._silence_timers == {}


async def test_clamp_is_not_on_battery(hass: HomeAssistant, freezer, entry) -> None:
    """Usb 0 of a clamp is not a power cut; its low cell still shows."""
    await clamp_probe(hass)
    fire(hass, CLAMP_STATE, clamp_state(10, 3.9, 0))
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_2_on_battery") == "off"
    assert binary_state_of(hass, "home_radiator_2_battery_low") == "off"
    assert state_of(hass, "home_boards_on_battery") == "0"

    fire(hass, CLAMP_STATE, clamp_state(10, 3.35, 1))
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_2_on_battery") == "off"
    assert binary_state_of(hass, "home_radiator_2_battery_low") == "on"
    assert state_of(hass, "home_boards_on_battery") == "0"
    assert state_of(hass, "home_boards_battery_low") == "1"
    data = await async_get_config_entry_diagnostics(hass, entry)
    assert data["board_power"][CLAMP_LWT] == {
        "usb": False,
        "battery_v": 3.35,
        "battery_low": True,
        "clamp": True,
        "pct": None,
        "level": None,
        "state": None,
        "cell": None,
    }


async def test_clamp_and_fixed_board_on_one_radiator(hass: HomeAssistant, freezer, entry) -> None:
    """A fixed board in a power cut still turns On battery on beside a clamp."""
    await clamp_probe(hass)
    fire(hass, f"{BASE}/probe/{PROBE_B}/map", {"radiator": 2, "side": "outlet"})
    fire(hass, CLAMP_STATE, clamp_state())
    fire(hass, STATE, {"Board": BOARD, "Power": {"Usb": 1, "BatteryV": 3.3, "BatteryLow": 0}})
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_2_on_battery") == "off"
    fire(hass, STATE, {"Board": BOARD, "Power": {"Usb": 0, "BatteryV": 3.3, "BatteryLow": 0}})
    await hass.async_block_till_done()
    assert binary_state_of(hass, "home_radiator_2_on_battery") == "on"
    assert state_of(hass, "home_boards_on_battery") == "1"


async def test_other_kind_is_a_fixed_board(hass: HomeAssistant, freezer, entry) -> None:
    """Only Kind clamp changes how Usb is read."""
    await map_both(hass)
    for kind in ("fixed", 1, None):
        fire(
            hass,
            STATE,
            {"Kind": kind, "Power": {"Usb": 0, "BatteryV": 3.3, "BatteryLow": 0}},
        )
        await hass.async_block_till_done()
        assert binary_state_of(hass, "home_radiator_1_on_battery") == "on"
