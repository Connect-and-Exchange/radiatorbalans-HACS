"""Dashboard cards of the Radiator Sensors integration.

The integration serves one JavaScript file with three custom cards (heat
pump, floor heating, radiators) and has the frontend load it on every page,
so the cards are in the card picker without the user adding a resource.
"""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

CARDS_FILE = "radiator-sensors-cards.js"
CARDS_URL = f"/{DOMAIN}/{CARDS_FILE}"
CARDS_PATH = Path(__file__).parent / "www" / CARDS_FILE


async def async_register_cards(hass: HomeAssistant) -> bool:
    """Serve the cards and have the frontend load them.

    Returns False when Home Assistant runs without its web server or without
    its frontend; the integration itself works without the cards.
    """
    if getattr(hass, "http", None) is None or "frontend" not in hass.config.components:
        _LOGGER.debug("No web server or no frontend: the dashboard cards are not offered")
        return False
    try:
        from homeassistant.components.frontend import add_extra_js_url  # noqa: PLC0415
        from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415
    except ImportError:  # pragma: no cover - a Home Assistant without frontend
        return False

    integration = await async_get_integration(hass, DOMAIN)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARDS_URL, str(CARDS_PATH), False)]
    )
    # The version in the address makes a browser fetch the file anew after an update.
    add_extra_js_url(hass, f"{CARDS_URL}?v={integration.version}")
    return True
