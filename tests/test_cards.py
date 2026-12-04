"""The dashboard cards: one JavaScript file, served and loaded by the integration."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant

from custom_components.radiator_sensors.const import DOMAIN
from custom_components.radiator_sensors.frontend import (
    CARDS_PATH,
    CARDS_URL,
    async_register_cards,
)

CARD_TYPES = (
    "radiator-sensors-heat-pump-card",
    "radiator-sensors-floor-card",
    "radiator-sensors-radiators-card",
)


def test_cards_file_holds_the_three_cards() -> None:
    """The file is shipped and names each card and the integration."""
    text = CARDS_PATH.read_text(encoding="utf-8")
    for card in CARD_TYPES:
        assert f'"{card}"' in text
    assert f'const DOMAIN = "{DOMAIN}"' in text


async def test_cards_version_follows_the_manifest(hass: HomeAssistant, entry) -> None:
    """The version the file reports is the integration's."""
    from homeassistant.loader import async_get_integration

    integration = await async_get_integration(hass, DOMAIN)
    assert f'const VERSION = "{integration.version}"' in CARDS_PATH.read_text(encoding="utf-8")


async def test_no_frontend_no_cards(hass: HomeAssistant, entry) -> None:
    """Without the frontend the integration works and offers no cards."""
    assert "frontend" not in hass.config.components
    assert await async_register_cards(hass) is False


async def test_cards_are_served_and_loaded(hass: HomeAssistant, entry) -> None:
    """With web server and frontend the file gets an address and is loaded."""
    hass.config.components.add("frontend")
    http = MagicMock()
    http.async_register_static_paths = AsyncMock()
    with (
        patch.object(hass, "http", http, create=True),
        patch("homeassistant.components.frontend.add_extra_js_url") as add_url,
    ):
        assert await async_register_cards(hass) is True
    (paths,) = http.async_register_static_paths.call_args.args
    assert [(p.url_path, p.path) for p in paths] == [(CARDS_URL, str(CARDS_PATH))]
    url = add_url.call_args.args[1]
    assert url.startswith(f"{CARDS_URL}?v=")
    hass.config.components.remove("frontend")
