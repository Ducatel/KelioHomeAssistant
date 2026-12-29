"""Config flow for the Kelio integration (native RPC client)."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_EMPLOYEE_NAME,
    CONF_KELIO_URL,
    CONF_PASSWORD,
    CONF_SCAN_HOURS,
    CONF_USERNAME,
    CONF_WEEKS_AHEAD,
    DEFAULT_EMPLOYEE_NAME,
    DEFAULT_SCAN_HOURS,
    DEFAULT_WEEKS_AHEAD,
    DOMAIN,
    KELIO_URL_EXAMPLE,
)
from .kelio_rpc import KelioAuthError, KelioRpcClient, KelioRpcError


def _password_selector() -> TextSelector:
    """Return a selector which keeps the password hidden while typing."""
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


STEP_USER_SCHEMA = vol.Schema(
    {
        # There is deliberately no default URL: the example belongs in the
        # field description so credentials cannot be sent to a placeholder host.
        vol.Required(CONF_KELIO_URL): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): _password_selector(),
        vol.Required(CONF_EMPLOYEE_NAME, default=DEFAULT_EMPLOYEE_NAME): str,
    }
)


async def _async_validate_login(url: str, username: str, password: str) -> None:
    """Open and close one Kelio session to validate the supplied credentials."""
    async with KelioRpcClient(url, username, password) as client:
        await client.login()


def validate_kelio_url(url: str) -> str | None:
    """Normalized https URL of the Kelio portal, or None if invalid.

    Credentials are sent to this URL: anything but https is refused, and the
    scheme/host must be parseable (the RPC client builds every request path
    from it).
    """
    url = url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.netloc:
        return None
    return url


class KelioConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Kelio config flow."""

    VERSION = 3

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """First step: Kelio connection + tracked employee."""
        errors: dict[str, str] = {}
        if user_input is not None:
            url = validate_kelio_url(user_input[CONF_KELIO_URL])
            if url is None:
                errors[CONF_KELIO_URL] = "invalid_url"
            else:
                user_input = {**user_input, CONF_KELIO_URL: url}
                await self.async_set_unique_id(
                    f"{DOMAIN}_{url}_{user_input[CONF_USERNAME]}"
                )
                self._abort_if_unique_id_configured()
                try:
                    await _async_validate_login(
                        url, user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                    )
                except KelioAuthError:
                    errors["base"] = "invalid_auth"
                except KelioRpcError:
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_create_entry(title="Kelio", data=user_input)

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_SCHEMA,
            errors=errors,
            description_placeholders={"kelio_url_example": KELIO_URL_EXAMPLE},
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]):
        """Handle reauthentication after Kelio refuses the saved credentials."""
        entry_id = self.context.get("entry_id")
        self._reauth_entry = (
            self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        )
        if self._reauth_entry is None:
            return self.async_abort(reason="reauth_entry_not_found")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ):
        """Ask for a new password and validate it before saving it."""
        errors: dict[str, str] = {}
        entry = self._reauth_entry
        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            try:
                await _async_validate_login(
                    entry.data[CONF_KELIO_URL],
                    entry.data[CONF_USERNAME],
                    password,
                )
            except KelioAuthError:
                errors["base"] = "invalid_auth"
            except KelioRpcError:
                errors["base"] = "cannot_connect"
            else:
                self.hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, CONF_PASSWORD: password},
                )
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {vol.Required(CONF_PASSWORD): _password_selector()}
            ),
            errors=errors,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return KelioOptionsFlow()


class KelioOptionsFlow(config_entries.OptionsFlow):
    """Options: tracked employee, scan frequency, and weeks to monitor."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        data = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_EMPLOYEE_NAME,
                        default=data.get(CONF_EMPLOYEE_NAME) or DEFAULT_EMPLOYEE_NAME,
                    ): str,
                    vol.Required(
                        CONF_SCAN_HOURS, default=int(data.get(CONF_SCAN_HOURS, DEFAULT_SCAN_HOURS))
                    ): NumberSelector(
                        NumberSelectorConfig(min=1, max=168, step=1, mode=NumberSelectorMode.BOX)
                    ),
                    vol.Required(
                        CONF_WEEKS_AHEAD, default=int(data.get(CONF_WEEKS_AHEAD, DEFAULT_WEEKS_AHEAD))
                    ): NumberSelector(
                        NumberSelectorConfig(min=1, max=4, step=1, mode=NumberSelectorMode.BOX)
                    ),
                }
            ),
        )
