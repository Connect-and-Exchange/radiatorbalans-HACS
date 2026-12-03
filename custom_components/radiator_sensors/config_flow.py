"""Config flow and options flow of the Radiator Sensors integration."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.components import mqtt
from homeassistant.config_entries import (
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
from homeassistant.helpers.service_info.mqtt import MqttServiceInfo

from .const import (
    CONF_BASE,
    CONF_RADIATORS,
    CONF_SITE,
    DEFAULT_BASE,
    DEFAULT_RADIATORS,
    DEFAULT_SITE,
    DOMAIN,
    GROUP_PLANT,
    MAX_FLOOR_LOOP,
    MAX_RADIATORS,
    PLANT_KEYS,
    SIDE_INLET,
    SIDE_OUTLET,
    floor_group,
    floor_loop_of,
)
from .hub import Probe, RadiatorHub

DISCOVERY_TOPIC_RE = re.compile(
    rf"^{re.escape(DEFAULT_BASE)}/([^/+#\s]+)/probe/[0-9A-F]{{16}}/info$"
)
SITE_RE = re.compile(r"^[^/+#\s]+$")
NO_PROBE = "none"
CONF_RADIATOR = "radiator"
CONF_NAME = "name"
CONF_FLOOR = "floor"
CONF_LOOP = "loop"

_COUNT_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=1, max=MAX_RADIATORS, step=1, mode=NumberSelectorMode.BOX)
)


def _valid_base(base: str) -> bool:
    if not base or base.startswith("/") or base.endswith("/") or " " in base:
        return False
    try:
        mqtt.valid_publish_topic(base)
    except vol.Invalid:
        return False
    return True


class RadiatorSensorsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up one site."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize."""
        self._site = DEFAULT_SITE

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> RadiatorSensorsOptionsFlow:
        """Return the options flow."""
        return RadiatorSensorsOptionsFlow()

    def _create(self, site: str, base: str, radiators: int) -> ConfigFlowResult:
        return self.async_create_entry(
            title=f"Radiator Sensors ({site})",
            data={CONF_SITE: site, CONF_BASE: base, CONF_RADIATORS: radiators},
        )

    async def async_step_mqtt(self, discovery_info: MqttServiceInfo) -> ConfigFlowResult:
        """Handle a probe's info message seen on the broker."""
        match = DISCOVERY_TOPIC_RE.match(discovery_info.topic)
        if match is None or not discovery_info.payload:
            return self.async_abort(reason="invalid_discovery_info")
        self._site = match[1]
        await self.async_set_unique_id(self._site)
        self._abort_if_unique_id_configured()
        self.context["title_placeholders"] = {"site": self._site}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the user to confirm the site that was found."""
        if user_input is not None:
            return self._create(self._site, DEFAULT_BASE, int(user_input[CONF_RADIATORS]))
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_RADIATORS, default=DEFAULT_RADIATORS): _COUNT_SELECTOR}
            ),
            description_placeholders={"site": self._site},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set up a site by hand."""
        if not self.hass.config_entries.async_entries(mqtt.DOMAIN):
            return self.async_abort(reason="mqtt_required")
        errors: dict[str, str] = {}
        if user_input is not None:
            site = user_input[CONF_SITE].strip()
            base = user_input[CONF_BASE].strip()
            if not SITE_RE.match(site):
                errors[CONF_SITE] = "invalid_site"
            if not _valid_base(base):
                errors[CONF_BASE] = "invalid_base"
            if not errors:
                await self.async_set_unique_id(site)
                self._abort_if_unique_id_configured()
                return self._create(site, base, int(user_input[CONF_RADIATORS]))
        schema = vol.Schema(
            {
                vol.Required(CONF_SITE, default=DEFAULT_SITE): TextSelector(),
                vol.Required(CONF_BASE, default=DEFAULT_BASE): TextSelector(),
                vol.Required(CONF_RADIATORS, default=DEFAULT_RADIATORS): _COUNT_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )


class RadiatorSensorsOptionsFlow(OptionsFlow):
    """Name the radiators and map the probes to them, and to the heat pump
    and the floor heating.

    Everything is read from and written to the broker; the menu comes back
    after each change so several radiators can be done in one go.
    """

    def __init__(self) -> None:
        """Initialize."""
        self._number: int | None = None
        self._loop: int | None = None

    @property
    def _hub(self) -> RadiatorHub:
        return self.config_entry.runtime_data

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "map_select",
                "map_plant",
                "map_manifold",
                "map_floor_select",
                "radiator_select",
                "radiator_count",
                "finish",
            ],
        )

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Close the options."""
        return self.async_create_entry(data={})

    # ------------------------------------------------------------- radiators

    def _radiator_selector(self) -> SelectSelector:
        return SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(
                        value=str(number),
                        label=f"{number} · {self._hub.radiators[number].name}",
                    )
                    for number in sorted(self._hub.radiators)
                ],
                mode=SelectSelectorMode.DROPDOWN,
            )
        )

    async def async_step_radiator_count(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set the number of radiators."""
        if user_input is not None:
            count = int(user_input[CONF_RADIATORS])
            await self._hub.async_set_count(count)
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, CONF_RADIATORS: count},
            )
            return await self.async_step_init()
        current = max(self._hub.radiators, default=0) or self.config_entry.data.get(
            CONF_RADIATORS, DEFAULT_RADIATORS
        )
        return self.async_show_form(
            step_id="radiator_count",
            data_schema=vol.Schema(
                {vol.Required(CONF_RADIATORS, default=current): _COUNT_SELECTOR}
            ),
        )

    async def async_step_radiator_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the radiator to name."""
        if not self._hub.radiators:
            return self.async_abort(reason="no_radiators")
        if user_input is not None:
            self._number = int(user_input[CONF_RADIATOR])
            return await self.async_step_radiator_edit()
        return self.async_show_form(
            step_id="radiator_select",
            data_schema=vol.Schema(
                {vol.Required(CONF_RADIATOR): self._radiator_selector()}
            ),
        )

    async def async_step_radiator_edit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Name a radiator and set its floor."""
        assert self._number is not None
        radiator = self._hub.radiators.get(self._number)
        if radiator is None:
            return await self.async_step_init()
        if user_input is not None:
            floor = user_input.get(CONF_FLOOR)
            await self._hub.async_set_radiator(
                self._number,
                user_input[CONF_NAME],
                int(floor) if floor is not None else None,
            )
            return await self.async_step_init()
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Optional(CONF_FLOOR): NumberSelector(
                    NumberSelectorConfig(
                        min=-2, max=20, step=1, mode=NumberSelectorMode.BOX
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="radiator_edit",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_NAME: radiator.name, CONF_FLOOR: radiator.floor}
            ),
            description_placeholders={"number": str(self._number)},
        )

    # ---------------------------------------------------------------- mapping

    def _probe_label(self, probe: Probe) -> str:
        hub = self._hub
        parts = [probe.probe_id]
        if probe.temperature is not None:
            parts.append(f"{probe.temperature:.1f} °C")
        if probe.board:
            parts.append(probe.board)
        if not hub.probe_available(probe):
            parts.append("offline")
        if probe.plant is not None:
            parts.append(f"→ heat pump ({probe.plant})")
        elif probe.floor is not None:
            where = "manifold" if probe.floor == 0 else f"floor loop {probe.floor}"
            parts.append(f"→ {where} ({probe.side})")
        elif hub.probe_mapped(probe):
            assert probe.radiator is not None
            parts.append(f"→ {hub.radiators[probe.radiator].name} ({probe.side})")
        return " · ".join(parts)

    def _probe_selector(self) -> SelectSelector:
        options = [SelectOptionDict(value=NO_PROBE, label="—")]
        options.extend(
            SelectOptionDict(value=probe_id, label=self._probe_label(probe))
            for probe_id, probe in sorted(self._hub.probes.items())
        )
        return SelectSelector(
            SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
        )

    async def async_step_map_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the radiator to map probes to."""
        if not self._hub.radiators:
            return self.async_abort(reason="no_radiators")
        if user_input is not None:
            self._number = int(user_input[CONF_RADIATOR])
            return await self.async_step_map_probes()
        return self.async_show_form(
            step_id="map_select",
            data_schema=vol.Schema(
                {vol.Required(CONF_RADIATOR): self._radiator_selector()}
            ),
        )

    async def async_step_map_probes(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the inlet and the outlet probe of a radiator."""
        assert self._number is not None
        hub = self._hub
        radiator = hub.radiators.get(self._number)
        if radiator is None:
            return await self.async_step_init()
        errors: dict[str, str] = {}
        if user_input is not None:
            inlet = user_input[SIDE_INLET]
            outlet = user_input[SIDE_OUTLET]
            if inlet != NO_PROBE and inlet == outlet:
                errors["base"] = "same_probe"
            else:
                # Clear first, so a probe can swap sides without being cleared again.
                for side, probe_id in ((SIDE_INLET, inlet), (SIDE_OUTLET, outlet)):
                    if probe_id == NO_PROBE:
                        await hub.async_set_side(self._number, side, None)
                for side, probe_id in ((SIDE_INLET, inlet), (SIDE_OUTLET, outlet)):
                    if probe_id != NO_PROBE:
                        await hub.async_set_side(self._number, side, probe_id)
                return await self.async_step_init()

        def current(side: str) -> str:
            probe = hub.probe_for(self._number, side)  # type: ignore[arg-type]
            return probe.probe_id if probe else NO_PROBE

        selector = self._probe_selector()
        schema = vol.Schema(
            {
                vol.Required(SIDE_INLET, default=current(SIDE_INLET)): selector,
                vol.Required(SIDE_OUTLET, default=current(SIDE_OUTLET)): selector,
            }
        )
        return self.async_show_form(
            step_id="map_probes",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={
                "number": str(self._number),
                "name": radiator.name,
            },
        )

    # ------------------------------------------- heat pump and floor heating

    async def _async_step_places(
        self,
        step_id: str,
        group: str,
        slots: tuple[str, ...],
        user_input: dict[str, Any] | None,
        placeholders: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Choose the probe of each place of the heat pump, the manifold or a loop."""
        hub = self._hub
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = [user_input[slot] for slot in slots if user_input[slot] != NO_PROBE]
            if len(chosen) != len(set(chosen)):
                errors["base"] = "probe_twice"
            else:
                await hub.async_set_places(
                    group,
                    {
                        slot: None if user_input[slot] == NO_PROBE else user_input[slot]
                        for slot in slots
                    },
                )
                return await self.async_step_init()

        def current(slot: str) -> str:
            probe = hub.place_probe(group, slot)
            return probe.probe_id if probe else NO_PROBE

        selector = self._probe_selector()
        schema = vol.Schema(
            {vol.Required(slot, default=current(slot)): selector for slot in slots}
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_map_plant(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the probes of the seven points of the heat pump."""
        return await self._async_step_places(
            "map_plant", GROUP_PLANT, PLANT_KEYS, user_input
        )

    async def async_step_map_manifold(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the supply and the return probe of the floor heating manifold."""
        return await self._async_step_places(
            "map_manifold", floor_group(0), (SIDE_INLET, SIDE_OUTLET), user_input
        )

    async def async_step_map_floor_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the floor loop to map probes to."""
        if user_input is not None:
            self._loop = int(user_input[CONF_LOOP])
            return await self.async_step_map_floor()
        loops = sorted(
            loop
            for group in self._hub.groups
            if (loop := floor_loop_of(group)) is not None and loop > 0
        )
        return self.async_show_form(
            step_id="map_floor_select",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LOOP, default=1): NumberSelector(
                        NumberSelectorConfig(
                            min=1,
                            max=MAX_FLOOR_LOOP,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                        )
                    )
                }
            ),
            description_placeholders={
                "loops": ", ".join(str(loop) for loop in loops) or "—"
            },
        )

    async def async_step_map_floor(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the inlet and the outlet probe of a floor loop."""
        assert self._loop is not None
        return await self._async_step_places(
            "map_floor",
            floor_group(self._loop),
            (SIDE_INLET, SIDE_OUTLET),
            user_input,
            {"number": str(self._loop)},
        )
