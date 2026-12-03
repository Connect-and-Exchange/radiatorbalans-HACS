"""Setup and the options screens."""

from __future__ import annotations

import json

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_MQTT, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo

from custom_components.radiator_sensors.const import DOMAIN

from .conftest import BASE, PROBE_A, PROBE_B, fire, published


def discovery(topic: str, payload: str = '{"id":"x"}') -> MqttServiceInfo:
    """Return what Home Assistant hands to the flow for a message."""
    return MqttServiceInfo(
        topic=topic,
        payload=payload,
        qos=0,
        retain=True,
        subscribed_topic="cande-rs/+/probe/+/info",
        timestamp=0.0,
    )


async def test_discovery_sets_up_a_site_once(hass: HomeAssistant, mqtt_mock) -> None:
    """A probe announcement offers the site; a second one does not offer it again."""
    info = discovery(f"cande-rs/attic/probe/{PROBE_A}/info")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_MQTT}, data=info
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"

    second = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_MQTT},
        data=discovery(f"cande-rs/attic/probe/{PROBE_B}/info"),
    )
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_in_progress"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"radiators": 4}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Radiator Sensors (attic)"
    assert result["data"] == {"site": "attic", "base": "cande-rs", "radiators": 4}
    await hass.async_block_till_done()

    third = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_MQTT}, data=info
    )
    assert third["type"] is FlowResultType.ABORT
    assert third["reason"] == "already_configured"


async def test_discovery_ignores_other_messages(hass: HomeAssistant, mqtt_mock) -> None:
    """An emptied announcement or another topic starts nothing."""
    for info in (
        discovery(f"cande-rs/home/probe/{PROBE_A}/info", ""),
        discovery("cande-rs/home/probe/not-a-probe/info"),
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_MQTT}, data=info
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "invalid_discovery_info"


async def test_manual_setup(hass: HomeAssistant, mqtt_mock) -> None:
    """A site can be set up by hand, with checks on what is typed."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"site": "ho/me", "base": "cande-rs/#", "radiators": 15}
    )
    assert result["errors"] == {"site": "invalid_site", "base": "invalid_base"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"site": "home", "base": "cande-rs", "radiators": 15}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"site": "home", "base": "cande-rs", "radiators": 15}


async def test_manual_setup_needs_mqtt(hass: HomeAssistant) -> None:
    """Without the MQTT integration the setup stops with a message."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "mqtt_required"


async def _menu(hass: HomeAssistant, entry: MockConfigEntry, choice: str) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": choice}
    )


async def test_options_name_a_radiator(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """Naming a radiator stores it on the broker and renames the device."""
    result = await _menu(hass, entry, "radiator_select")
    assert result["step_id"] == "radiator_select"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"radiator": "2"}
    )
    assert result["step_id"] == "radiator_edit"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"name": "Slaapkamer 1", "floor": 1}
    )
    assert result["type"] is FlowResultType.MENU  # back at the menu
    assert published(mqtt_mock, f"{BASE}/radiator/2/config")[-1] == json.dumps(
        {"name": "Slaapkamer 1", "floor": 1}, ensure_ascii=False
    )
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, "home_radiator_2")})
    assert device is not None and device.name == "Slaapkamer 1"

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_options_map_probes(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """The mapping screen lists the probes and publishes the choice."""
    result = await _menu(hass, entry, "map_select")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"radiator": "1"}
    )
    assert result["step_id"] == "map_probes"
    options = result["data_schema"].schema["inlet"].config["options"]
    labels = {option["value"]: option["label"] for option in options}
    assert set(labels) == {"none", PROBE_A, PROBE_B}
    assert "45.3 °C" in labels[PROBE_A] and "radsens_CEB394" in labels[PROBE_A]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"inlet": PROBE_A, "outlet": PROBE_A}
    )
    assert result["errors"] == {"base": "same_probe"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"inlet": PROBE_A, "outlet": PROBE_B}
    )
    assert result["type"] is FlowResultType.MENU
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map") == [
        json.dumps({"radiator": 1, "side": "inlet"})
    ]
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_B}/map") == [
        json.dumps({"radiator": 1, "side": "outlet"})
    ]

    # Swap the sides, then clear the outlet.
    hub = entry.runtime_data
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "map_select"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"radiator": "1"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"inlet": PROBE_B, "outlet": PROBE_A}
    )
    assert hub.probe_for(1, "inlet").probe_id == PROBE_B
    assert hub.probe_for(1, "outlet").probe_id == PROBE_A
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[-1] == json.dumps(
        {"radiator": 1, "side": "outlet"}
    )

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "map_select"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"radiator": "1"}
    )
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"inlet": PROBE_B, "outlet": "none"}
    )
    assert hub.probe_for(1, "outlet") is None
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[-1] == ""


async def test_options_number_of_radiators(hass: HomeAssistant, mqtt_mock, entry) -> None:
    """Lowering the number removes radiators and the mapping on them."""
    fire(hass, f"{BASE}/probe/{PROBE_A}/map", {"radiator": 3, "side": "inlet"})
    await hass.async_block_till_done()
    registry = dr.async_get(hass)

    result = await _menu(hass, entry, "radiator_count")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"radiators": 2}
    )
    assert result["type"] is FlowResultType.MENU
    await hass.async_block_till_done()
    assert published(mqtt_mock, f"{BASE}/radiator/3/config")[-1] == ""
    assert published(mqtt_mock, f"{BASE}/probe/{PROBE_A}/map")[-1] == ""
    assert registry.async_get_device(identifiers={(DOMAIN, "home_radiator_3")}) is None
    assert entry.data["radiators"] == 2

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "radiator_count"}
    )
    await hass.config_entries.options.async_configure(result["flow_id"], {"radiators": 4})
    await hass.async_block_till_done()
    assert registry.async_get_device(identifiers={(DOMAIN, "home_radiator_4")})
    assert sorted(entry.runtime_data.radiators) == [1, 2, 3, 4]


async def test_probe_announcement_on_the_broker_starts_the_flow(
    hass: HomeAssistant, mqtt_mock
) -> None:
    """Home Assistant's MQTT integration offers the site when a board announces a probe."""
    from datetime import timedelta

    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from homeassistant.util import dt as dt_util

    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
    await hass.async_block_till_done()
    fire(hass, f"cande-rs/home/probe/{PROBE_A}/info", {"id": PROBE_A, "board": "b"})
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["step_id"] == "confirm"
    assert flows[0]["context"]["unique_id"] == "home"
