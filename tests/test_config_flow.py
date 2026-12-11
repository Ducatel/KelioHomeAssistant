"""Tests for the config flow helpers — offline."""

from custom_components.kelio.config_flow import validate_kelio_url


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
