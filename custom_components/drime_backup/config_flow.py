"""Configure and reconnect a Drime backup location."""

import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ACCESS_TOKEN, CONF_TOKEN
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.config_entry_oauth2_flow import AbstractOAuth2FlowHandler
from homeassistant.helpers.instance_id import async_get as async_get_instance_id
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    DrimeClient,
    DrimeError,
    EntryMissing,
    InvalidFolder,
    InvalidToken,
    PermissionDenied,
)
from .const import (
    AUTH_IMPLEMENTATION,
    CONF_APP_FOLDER_ID,
    CONF_DELETE_PERMANENTLY,
    CONF_FOLDER_ID,
    CONF_FOLDER_NAME,
    DOMAIN,
    OAUTH_ANALYTICS_SCOPE,
    OAUTH_SCOPES,
)

_LOGGER = logging.getLogger(__name__)
_TOKEN_FIELD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_PARENT_FOLDER = "Home Assistant"


def _folder_name(value: str) -> str:
    name = value.strip()
    if (
        not name
        or name in {".", ".."}
        or len(name) > 100
        or any(char in '/\\:*?"<>|' or ord(char) < 32 for char in name)
    ):
        raise vol.Invalid("Enter a valid Drime folder name")
    return name


def _folder_error(err: DrimeError) -> str:
    if isinstance(err, PermissionDenied):
        return "permission_denied"
    if isinstance(err, InvalidToken):
        return "invalid_auth"
    if isinstance(err, InvalidFolder) or err.status in {409, 422}:
        return "invalid_folder"
    return "cannot_connect"


class DrimeBackupConfigFlow(AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Configure Drime with browser sign-in or a personal API token."""

    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._oauth_data: dict[str, Any] = {}
        self._request_analytics = False

    @property
    def logger(self) -> logging.Logger:
        """Return the Drime Backup logger for the OAuth flow."""
        return _LOGGER

    @property
    def extra_authorize_data(self) -> dict[str, str]:
        """Request the permissions required to store and retrieve backups."""
        scope = (
            f"{OAUTH_SCOPES} {OAUTH_ANALYTICS_SCOPE}"
            if self._request_analytics
            else OAUTH_SCOPES
        )
        return {"scope": scope}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Expose the backup deletion preference."""
        return DrimeOptionsFlow()

    def _client(self, token: str) -> DrimeClient:
        if not token or any(char.isspace() for char in token):
            raise InvalidToken("Enter a valid Drime API token")
        return DrimeClient(async_get_clientsession(self.hass), token)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Let the user choose how to connect to Drime."""
        return self.async_show_menu(
            step_id="user", menu_options=["oauth_login", "api_token"]
        )

    async def async_step_oauth_login(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Start Drime browser sign-in via Home Assistant's application credentials."""
        return await self.async_step_pick_implementation()

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Validate app-folder access after Drime signs the user in."""
        token = data[CONF_TOKEN]
        if not token.get("access_token") or not token.get("refresh_token"):
            return self.async_abort(reason="oauth_error")
        if "scope" in token and not set(OAUTH_SCOPES.split()).issubset(
            str(token["scope"]).split()
        ):
            return self.async_abort(reason="oauth_scope_missing")

        try:
            client = self._client(token[CONF_ACCESS_TOKEN])
            app_folder = await client.get_application_folder()
        except DrimeError as err:
            return self.async_abort(reason=_folder_error(err))
        if app_folder is None:
            return self.async_abort(reason="oauth_app_folder_required")

        if self.source in {SOURCE_REAUTH, SOURCE_RECONFIGURE}:
            entry = (
                self._get_reauth_entry()
                if self.source == SOURCE_REAUTH
                else self._get_reconfigure_entry()
            )
            if app_folder.id != entry.data[CONF_APP_FOLDER_ID]:
                return self.async_abort(reason="oauth_wrong_folder")
            try:
                await client.get_folder(entry.data[CONF_FOLDER_ID])
            except (EntryMissing, InvalidFolder):
                return self.async_abort(reason="oauth_wrong_folder")
            except DrimeError as err:
                return self.async_abort(reason=_folder_error(err))
            if self._request_analytics:
                try:
                    await client.get_storage_usage()
                except PermissionDenied:
                    return self.async_abort(reason="analytics_permission_denied")
                except DrimeError as err:
                    return self.async_abort(reason=_folder_error(err))
            return self.async_update_reload_and_abort(entry, data_updates=data)

        await self.async_set_unique_id(f"oauth_{app_folder.id}")
        self._abort_if_unique_id_configured()
        self._oauth_data = {**data, CONF_APP_FOLDER_ID: app_folder.id}
        return await self.async_step_oauth_folder()

    async def async_step_oauth_folder(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create or reconnect a backup folder inside the app's Drime folder."""
        errors: dict[str, str] = {}
        instance_id = await async_get_instance_id(self.hass)
        folder_name = f"backups_{instance_id[:8]}"
        if user_input is not None:
            folder_name = user_input[CONF_FOLDER_NAME]
            try:
                folder_name = _folder_name(folder_name)
                token = self._oauth_data[CONF_TOKEN][CONF_ACCESS_TOKEN]
                folder = await self._client(token).ensure_folder(
                    folder_name, self._oauth_data[CONF_APP_FOLDER_ID]
                )
            except vol.Invalid:
                errors[CONF_FOLDER_NAME] = "invalid_folder_name"
            except DrimeError as err:
                errors["base"] = _folder_error(err)
            else:
                return self.async_create_entry(
                    title=f"Drime Backup ({folder_name})",
                    data={
                        **self._oauth_data,
                        CONF_FOLDER_ID: folder.id,
                        CONF_FOLDER_NAME: folder_name,
                    },
                )
        return self.async_show_form(
            step_id="oauth_folder",
            data_schema=vol.Schema(
                {vol.Required(CONF_FOLDER_NAME, default=folder_name): str}
            ),
            errors=errors,
        )

    async def async_step_api_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create or reconnect a dedicated backup folder using a personal token."""
        errors: dict[str, str] = {}
        instance_id = await async_get_instance_id(self.hass)
        folder_name = f"backups_{instance_id[:8]}"
        if user_input is not None:
            folder_name = user_input[CONF_FOLDER_NAME]
            token = user_input[CONF_ACCESS_TOKEN].strip()
            try:
                folder_name = _folder_name(folder_name)
                client = self._client(token)
                parent = await client.ensure_folder(_PARENT_FOLDER)
                folder = await client.ensure_folder(folder_name, parent.id)
            except vol.Invalid:
                errors[CONF_FOLDER_NAME] = "invalid_folder_name"
            except DrimeError as err:
                errors["base"] = _folder_error(err)
            else:
                await self.async_set_unique_id(str(folder.id))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Drime Backup ({folder_name})",
                    data={
                        CONF_ACCESS_TOKEN: token,
                        CONF_FOLDER_ID: folder.id,
                        CONF_FOLDER_NAME: folder_name,
                    },
                )
        return self.async_show_form(
            step_id="api_token",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ACCESS_TOKEN): _TOKEN_FIELD,
                    vol.Required(CONF_FOLDER_NAME, default=folder_name): str,
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Reconnect with the authentication method already used by the entry."""
        if AUTH_IMPLEMENTATION in entry_data:
            return await self.async_step_oauth_reauth()
        return await self.async_step_reauth_confirm()

    async def async_step_oauth_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm Drime browser sign-in for an existing location."""
        if user_input is None:
            return self.async_show_form(
                step_id="oauth_reauth", data_schema=vol.Schema({})
            )
        entry = self._get_reauth_entry()
        self._request_analytics = (
            OAUTH_ANALYTICS_SCOPE in entry.data[CONF_TOKEN].get("scope", "").split()
        )
        return await self.async_step_pick_implementation(
            {"implementation": entry.data[AUTH_IMPLEMENTATION]}
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the configuration actions available for this location."""
        if AUTH_IMPLEMENTATION in self._get_reconfigure_entry().data:
            return self.async_show_menu(
                step_id="reconfigure", menu_options=["rename_folder", "storage_access"]
            )
        return await self.async_step_rename_folder()

    async def async_step_rename_folder(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Rename the existing Drime folder without changing the backup location ID."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        current_name = entry.data[CONF_FOLDER_NAME]
        if user_input is not None:
            try:
                name = _folder_name(user_input[CONF_FOLDER_NAME])
                if name != current_name:
                    await entry.runtime_data.rename_folder(
                        entry.data[CONF_FOLDER_ID], name
                    )
            except vol.Invalid:
                errors[CONF_FOLDER_NAME] = "invalid_folder_name"
            except DrimeError as err:
                errors["base"] = _folder_error(err)
            else:
                title = (
                    f"Drime Backup ({name})"
                    if entry.title == f"Drime Backup ({current_name})"
                    else entry.title
                )
                return self.async_update_reload_and_abort(
                    entry, title=title, data_updates={CONF_FOLDER_NAME: name}
                )
        return self.async_show_form(
            step_id="rename_folder",
            data_schema=vol.Schema(
                {vol.Required(CONF_FOLDER_NAME, default=current_name): str}
            ),
            errors=errors,
        )

    async def async_step_storage_access(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow account quota diagnostics after the user opts in."""
        if user_input is None:
            return self.async_show_form(
                step_id="storage_access", data_schema=vol.Schema({})
            )
        self._request_analytics = True
        return await self.async_step_pick_implementation(
            {"implementation": self._get_reconfigure_entry().data[AUTH_IMPLEMENTATION]}
        )

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Keep the existing location and replace its API token."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            token = user_input[CONF_ACCESS_TOKEN].strip()
            try:
                await self._client(token).get_folder(entry.data[CONF_FOLDER_ID])
            except InvalidToken:
                errors["base"] = "invalid_auth"
            except PermissionDenied:
                errors["base"] = "permission_denied"
            except (EntryMissing, InvalidFolder):
                errors["base"] = "invalid_folder"
            except DrimeError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_ACCESS_TOKEN: token}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_ACCESS_TOKEN): _TOKEN_FIELD}),
            errors=errors,
        )


class DrimeOptionsFlow(OptionsFlow):
    """Configure backup deletion behavior."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the current deletion preference."""
        if user_input is not None:
            return self.async_create_entry(
                title="", data={**self.config_entry.options, **user_input}
            )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_DELETE_PERMANENTLY,
                        default=self.config_entry.options.get(
                            CONF_DELETE_PERMANENTLY, False
                        ),
                    ): bool,
                }
            ),
        )
