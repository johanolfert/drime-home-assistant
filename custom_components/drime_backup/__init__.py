"""Make Drime available to Home Assistant's backup manager."""

import logging

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_TOKEN, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import (
    ImplementationUnavailableError,
    OAuth2Session,
    UnknownImplementationError,
    async_get_config_entry_implementation,
)

from .api import DrimeClient, InvalidToken
from .application_credentials import DrimeOAuthImplementation
from .const import AUTH_IMPLEMENTATION, DATA_LISTENERS

type DrimeConfigEntry = ConfigEntry[DrimeClient]
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: DrimeConfigEntry) -> None:
    """Set up a Drime backup location."""
    session = async_get_clientsession(hass)
    if AUTH_IMPLEMENTATION in entry.data:
        try:
            implementation = await async_get_config_entry_implementation(hass, entry)
        except UnknownImplementationError as err:
            raise ConfigEntryAuthFailed(
                "The Drime application credentials are missing"
            ) from err
        except ImplementationUnavailableError as err:
            raise ConfigEntryNotReady(
                "The Drime application credentials are unavailable"
            ) from err
        oauth_session = OAuth2Session(hass, entry, implementation)

        async def get_access_token() -> str:
            try:
                await oauth_session.async_ensure_token_valid()
            except ConfigEntryAuthFailed:
                raise InvalidToken("Drime authorization expired") from None
            return oauth_session.token[CONF_ACCESS_TOKEN]

        entry.runtime_data = DrimeClient(session, get_access_token)
    else:
        entry.runtime_data = DrimeClient(session, entry.data[CONF_ACCESS_TOKEN])

    await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR])

    @callback
    def notify_backup_manager() -> None:
        for listener in tuple(hass.data.get(DATA_LISTENERS, ())):
            listener()

    entry.async_on_unload(entry.async_on_state_change(notify_backup_manager))


async def async_unload_entry(hass: HomeAssistant, entry: DrimeConfigEntry) -> None:
    """Unload a Drime backup location."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, [Platform.SENSOR])


async def async_remove_entry(hass: HomeAssistant, entry: DrimeConfigEntry) -> None:
    """Revoke OAuth access when the integration is removed from Home Assistant."""
    if AUTH_IMPLEMENTATION not in entry.data:
        return
    try:
        implementation = await async_get_config_entry_implementation(hass, entry)
        if isinstance(implementation, DrimeOAuthImplementation):
            await implementation.async_revoke(entry.data[CONF_TOKEN]["refresh_token"])
    except (
        ClientError,
        TimeoutError,
        UnknownImplementationError,
        ImplementationUnavailableError,
    ):
        _LOGGER.warning(
            "Couldn't revoke Drime authorization. Disconnect it under Devices & apps in Drime"
        )
