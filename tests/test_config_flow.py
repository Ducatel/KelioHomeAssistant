"""Tests for the config flow helpers and forms — offline."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import voluptuous as vol
from homeassistant.helpers.selector import TextSelector, TextSelectorType

from custom_components.kelio import config_flow
from custom_components.kelio.config_flow import (
    STEP_USER_SCHEMA,
    KelioConfigFlow,
    validate_kelio_url,
)
from custom_components.kelio.const import (
    CONF_EMPLOYEE_NAME,
    CONF_KELIO_URL,
    CONF_PASSWORD,
    CONF_USERNAME,
    KELIO_URL_EXAMPLE,
)
from custom_components.kelio.kelio_rpc import KelioAuthError


def test_accepts_portal_url_with_login_path():
    assert validate_kelio_url("https://xxxxxx.kelio.io/open/login") == \
        "https://xxxxxx.kelio.io/open/login"


def test_accepts_bare_host_and_strips_trailing_slash():
    assert validate_kelio_url("https://kelio.example.com/") == "https://kelio.example.com"


def test_accepts_surrounding_whitespace():
    assert validate_kelio_url("  https://kelio.example.com  ") == "https://kelio.example.com"


def test_refuses_http():
    assert validate_kelio_url("http://kelio.example.com") is None


def test_refuses_scheme_less_and_garbage():
    assert validate_kelio_url("kelio.example.com") is None
    assert validate_kelio_url("not an url") is None
    assert validate_kelio_url("") is None


def _fields(schema):
    return {
        marker.schema: (marker, selector)
        for marker, selector in schema.schema.items()
    }


def test_user_schema_hides_password_and_does_not_prefill_url():
    fields = _fields(STEP_USER_SCHEMA)

    url_marker, _ = fields[CONF_KELIO_URL]
    assert url_marker.default is vol.UNDEFINED
    _, password = fields[CONF_PASSWORD]
    assert isinstance(password, TextSelector)
    assert password.config["type"] == TextSelectorType.PASSWORD


async def test_user_form_provides_url_example_as_a_description_placeholder():
    flow = _flow_with_form_mocks()

    result = await flow.async_step_user()

    assert result["description_placeholders"] == {
        "kelio_url_example": KELIO_URL_EXAMPLE
    }


def _user_input():
    return {
        CONF_KELIO_URL: "https://kelio.example.com/open/login",
        CONF_USERNAME: "manager",
        CONF_PASSWORD: "secret",
        CONF_EMPLOYEE_NAME: "DUPONT",
    }


def _flow_with_form_mocks():
    flow = KelioConfigFlow()
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    flow.async_create_entry = Mock(return_value={"type": "create_entry"})
    flow.async_show_form = Mock(side_effect=lambda **kwargs: kwargs)
    return flow


async def test_user_flow_validates_login_before_creating_entry(monkeypatch):
    flow = _flow_with_form_mocks()
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "_async_validate_login", validate)

    result = await flow.async_step_user(_user_input())

    validate.assert_awaited_once_with(
        "https://kelio.example.com/open/login", "manager", "secret"
    )
    assert result == {"type": "create_entry"}
    flow.async_create_entry.assert_called_once()


async def test_user_flow_does_not_create_entry_when_login_is_refused(monkeypatch):
    flow = _flow_with_form_mocks()
    validate = AsyncMock(side_effect=KelioAuthError("login refused"))
    monkeypatch.setattr(config_flow, "_async_validate_login", validate)

    result = await flow.async_step_user(_user_input())

    assert result["errors"] == {"base": "invalid_auth"}
    flow.async_create_entry.assert_not_called()


async def test_reauth_validates_and_saves_the_new_password(monkeypatch):
    flow = KelioConfigFlow()
    entry = SimpleNamespace(
        entry_id="entry-id",
        data={
            CONF_KELIO_URL: "https://kelio.example.com/open/login",
            CONF_USERNAME: "manager",
            CONF_PASSWORD: "old-secret",
        },
    )
    flow._reauth_entry = entry
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_update_entry=Mock(),
            async_reload=AsyncMock(),
        )
    )
    flow.async_abort = Mock(side_effect=lambda reason: {"reason": reason})
    validate = AsyncMock()
    monkeypatch.setattr(config_flow, "_async_validate_login", validate)

    result = await flow.async_step_reauth_confirm({CONF_PASSWORD: "new-secret"})

    validate.assert_awaited_once_with(
        "https://kelio.example.com/open/login", "manager", "new-secret"
    )
    flow.hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        data={
            CONF_KELIO_URL: "https://kelio.example.com/open/login",
            CONF_USERNAME: "manager",
            CONF_PASSWORD: "new-secret",
        },
    )
    flow.hass.config_entries.async_reload.assert_awaited_once_with("entry-id")
    assert result == {"reason": "reauth_successful"}
