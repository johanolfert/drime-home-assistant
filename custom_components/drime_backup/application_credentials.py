"""Support local Drime application credentials and PKCE."""

from typing import Any

from aiohttp import ClientTimeout
from homeassistant.components.application_credentials import ClientCredential
from homeassistant.core import HomeAssistant
from homeassistant.helpers import oauth2
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import (
    LocalOAuth2ImplementationWithPkce,
)

from .const import DOMAIN, OAUTH_AUTHORIZE_URL, OAUTH_REVOKE_URL, OAUTH_TOKEN_URL


class DrimeOAuthImplementation(LocalOAuth2ImplementationWithPkce):
    """Implement Drime's authorization code flow for a server application."""

    @property
    def name(self) -> str:
        """Return the label of the application's stored credentials."""
        return self.credential_name or self.client_id

    @property
    def service_domain(self) -> str:
        """Use Drime Backup for Home Assistant's shared OAuth errors."""
        return DOMAIN

    def __init__(
        self, hass: HomeAssistant, auth_domain: str, credential: ClientCredential
    ) -> None:
        super().__init__(
            hass,
            auth_domain,
            credential.client_id,
            OAUTH_AUTHORIZE_URL,
            OAUTH_TOKEN_URL,
            client_secret=credential.client_secret,
        )
        self.credential_name = credential.name

    async def _token_request(self, data: dict[str, Any]) -> dict[str, Any]:
        """Send application credentials only to Drime's token endpoint."""
        body, headers = oauth2.client_auth(
            data, self.client_id, self.client_secret, self.token_auth_method
        )
        return await oauth2.async_token_request(
            self.hass,
            self.token_url,
            body,
            domain=DOMAIN,
            headers=headers,
            allow_redirects=False,
        )

    async def async_revoke(self, refresh_token: str) -> None:
        """Disconnect the authorization when the location is removed."""
        body, headers = oauth2.client_auth(
            {"token": refresh_token, "token_type_hint": "refresh_token"},
            self.client_id,
            self.client_secret,
            self.token_auth_method,
        )
        async with async_get_clientsession(self.hass).post(
            OAUTH_REVOKE_URL,
            data=body,
            headers=headers,
            allow_redirects=False,
            timeout=ClientTimeout(total=10),
        ) as response:
            response.raise_for_status()


async def async_get_auth_implementation(
    hass: HomeAssistant, auth_domain: str, credential: ClientCredential
) -> DrimeOAuthImplementation:
    """Create a PKCE implementation for the selected Drime application."""
    return DrimeOAuthImplementation(hass, auth_domain, credential)


async def async_get_description_placeholders(hass: HomeAssistant) -> dict[str, str]:
    """Link to Drime's application registration instructions."""
    return {"more_info_url": "https://docs.drime.cloud/oauth/overview.md"}
