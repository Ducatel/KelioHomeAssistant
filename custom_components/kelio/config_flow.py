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
)

from .const import (
    CONF_EMPLOYEE_NAME,
    CONF_KELIO_URL,
    CONF_PASSWORD,
    CONF_SCAN_HOURS,
    CONF_USERNAME,
    CONF_WEEKS_AHEAD,
    DEFAULT_EMPLOYEE_NAME,
    DEFAULT_KELIO_URL,
    DEFAULT_SCAN_HOURS,
    DEFAULT_WEEKS_AHEAD,
    DOMAIN,
)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_KELIO_URL, default=DEFAULT_KELIO_URL): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_EMPLOYEE_NAME, default=DEFAULT_EMPLOYEE_NAME): str,
    }
)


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
                return self.async_create_entry(title="Kelio", data=user_input)

        return self.async_show_form(step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return KelioOptionsFlow()


class KelioOptionsFlow(config_entries.OptionsFlow):
    """Options: scan frequency, weeks to monitor."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        data = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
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
