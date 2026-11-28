"""Reading settings from environment variables."""

from __future__ import annotations

import pytest

from opensmith.config import Settings, events_root_from_api_url


def test_minimal_settings_and_defaults() -> None:
    settings = Settings.from_env({"FLAGSMITH_API_URL": "http://fs:8000/api/v1", "OPENSMITH_SERVER_KEYS": "ser.a"})
    assert settings.api_url == "http://fs:8000/api/v1/"
    assert settings.server_keys == ["ser.a"]
    assert settings.events_api_url == "http://fs:8000/api/"
    assert settings.refresh_seconds == 10
    assert settings.events_flush_seconds == 2
    assert settings.expose_on_bulk and settings.enable_analytics
    assert settings.exposure_window_seconds == 300
    assert settings.allow_origins == ["*"]
    assert (settings.host, settings.port) == ("0.0.0.0", 8080)


def test_everything_can_be_set() -> None:
    settings = Settings.from_env(
        {
            "FLAGSMITH_API_URL": "https://api.example/api/v1/",
            "OPENSMITH_SERVER_KEYS": "ser.a, ser.b",
            "OPENSMITH_REFRESH_SECONDS": "3",
            "OPENSMITH_EVENTS_FLUSH_SECONDS": "0.5",
            "OPENSMITH_EVENTS_API_URL": "https://events.example",
            "OPENSMITH_EXPOSE_ON_BULK": "false",
            "OPENSMITH_EXPOSURE_WINDOW_SECONDS": "0",
            "OPENSMITH_ENABLE_ANALYTICS": "0",
            "OPENSMITH_ALLOW_ORIGINS": "https://a.example,https://b.example",
            "OPENSMITH_HOST": "127.0.0.1",
            "OPENSMITH_PORT": "9000",
        }
    )
    assert settings.server_keys == ["ser.a", "ser.b"]
    assert settings.events_api_url == "https://events.example/"
    assert not settings.expose_on_bulk and not settings.enable_analytics
    assert settings.exposure_window_seconds == 0
    assert settings.allow_origins == ["https://a.example", "https://b.example"]
    assert (settings.refresh_seconds, settings.events_flush_seconds, settings.port) == (3, 0.5, 9000)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "FLAGSMITH_API_URL"),
        ({"FLAGSMITH_API_URL": "http://x/api/v1/"}, "OPENSMITH_SERVER_KEYS"),
        ({"FLAGSMITH_API_URL": "http://x/api/v1/", "OPENSMITH_SERVER_KEYS": "client_key"}, "ser."),
        (
            {
                "FLAGSMITH_API_URL": "http://x/api/v1/",
                "OPENSMITH_SERVER_KEYS": "ser.a",
                "OPENSMITH_EXPOSURE_WINDOW_SECONDS": "-1",
            },
            "0 or more",
        ),
        (
            {
                "FLAGSMITH_API_URL": "http://x/api/v1/",
                "OPENSMITH_SERVER_KEYS": "ser.a",
                "OPENSMITH_EXPOSURE_WINDOW_SECONDS": "soon",
            },
            "number of seconds",
        ),
    ],
)
def test_bad_settings_explain_themselves(env: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message.replace(".", r"\.")):
        Settings.from_env(env)


def test_events_root() -> None:
    assert events_root_from_api_url("http://h/api/v1/") == "http://h/api/"
    assert events_root_from_api_url("http://h/api/v1") == "http://h/api/"
    assert events_root_from_api_url("http://h/custom/") == "http://h/custom/"
