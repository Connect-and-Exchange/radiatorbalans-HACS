"""Fixtures for the Radiator Sensors tests."""

from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
import sys

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_mqtt_message,
    async_fire_time_changed,
)

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

# The repository root holds custom_components.
sys.path.insert(0, str(Path(__file__).parent.parent))

from custom_components.radiator_sensors.const import (  # noqa: E402
    CONF_BASE,
    CONF_RADIATORS,
    CONF_SITE,
    DOMAIN,
    SETTLE_SECONDS,
)

PROBE_A = "28FF641E8D3C0A45"
PROBE_B = "28AA5B7C1F2E3D90"
PROBE_C = "28CC00112233445566"[:16]
BOARD = "radsens_CEB394"
LWT = f"tele/{BOARD}/LWT"
BASE = "cande-rs/home"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load the integration from custom_components."""
    return


@pytest.fixture(autouse=True)
async def let_timers_run(hass: HomeAssistant):
    """After each test, let pending timers of MQTT and of the integration run."""
    yield
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=SETTLE_SECONDS + 1))
    await hass.async_block_till_done()


def fire(hass: HomeAssistant, topic: str, payload) -> None:
    """Deliver a message as the broker would."""
    if not isinstance(payload, str):
        payload = json.dumps(payload)
    async_fire_mqtt_message(hass, topic, payload)


def fire_probe(hass: HomeAssistant, probe_id: str, temperature: str, board: str = BOARD) -> None:
    """Deliver what a board sends for one probe."""
    fire(
        hass,
        f"{BASE}/probe/{probe_id}/info",
        {"id": probe_id, "board": board, "site": "home", "lwt": f"tele/{board}/LWT"},
    )
    fire(hass, f"{BASE}/probe/{probe_id}/status", "online")
    fire(hass, f"{BASE}/probe/{probe_id}/temperature", temperature)


async def settle(hass: HomeAssistant) -> None:
    """Let the start-up wait pass."""
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=SETTLE_SECONDS + 1))
    await hass.async_block_till_done()


def published(mqtt_mock, topic: str) -> list[str]:
    """Return the payloads published to a topic, all retained with QoS 1."""
    payloads = []
    for call in mqtt_mock.async_publish.call_args_list:
        if call.args[0] == topic:
            assert call.args[2] == 1 and call.args[3] is True, call
            payloads.append(call.args[1])
    return payloads


@pytest.fixture
async def entry(hass: HomeAssistant, mqtt_mock) -> MockConfigEntry:
    """Set up site home with 3 radiators and two probes on one board."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="home",
        title="Radiator Sensors (home)",
        data={CONF_SITE: "home", CONF_BASE: "cande-rs", CONF_RADIATORS: 3},
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    await settle(hass)
    fire(hass, LWT, "Online")
    fire_probe(hass, PROBE_A, "45.31")
    fire_probe(hass, PROBE_B, "38.87")
    await hass.async_block_till_done()
    fire(hass, LWT, "Online")
    await hass.async_block_till_done()
    return config_entry
