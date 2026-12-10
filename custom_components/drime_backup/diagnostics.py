"""Credential-free diagnostic export for Drime Backup."""

from homeassistant.core import HomeAssistant

from . import DrimeConfigEntry
from .const import AUTH_IMPLEMENTATION, CONF_DELETE_PERMANENTLY, CONF_FOLDER_ID


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: DrimeConfigEntry
) -> dict[str, object]:
    """Export only non-secret configuration and lifecycle values."""
    return {
        "authentication": "oauth" if AUTH_IMPLEMENTATION in entry.data else "api_token",
        "state": entry.state.value,
        "location_configured": CONF_FOLDER_ID in entry.data,
        "delete_permanently": entry.options.get(CONF_DELETE_PERMANENTLY, False),
    }
