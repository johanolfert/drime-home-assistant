"""System Health details for Drime Backup."""

from homeassistant.components.system_health import SystemHealthRegistration
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN


@callback
def async_register(hass: HomeAssistant, register: SystemHealthRegistration) -> None:
    """Register local integration health information."""
    register.async_register_info(system_health_info, "/config/backup/overview")


async def system_health_info(hass: HomeAssistant) -> dict[str, int]:
    """Count configured and loaded backup locations without calling Drime."""
    return {
        "configured_locations": len(hass.config_entries.async_entries(DOMAIN)),
        "loaded_locations": len(hass.config_entries.async_loaded_entries(DOMAIN)),
    }
