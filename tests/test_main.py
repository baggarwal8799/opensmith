"""Start-up: the ``opensmith`` command and building the registry from settings."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from flagsmith.models import DefaultFlag

from opensmith import __main__ as entry
from opensmith import sources
from opensmith.config import Settings
from opensmith.mapping import SubjectContext
from opensmith.sources import EnvironmentInfo, FlagsmithSource, Registry


def test_bad_settings_exit_with_code_2(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("FLAGSMITH_API_URL", raising=False)
    with pytest.raises(SystemExit) as exit_info:
        entry.main()
    assert exit_info.value.code == 2
    assert "FLAGSMITH_API_URL" in capsys.readouterr().err


def test_main_builds_the_app_and_serves_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLAGSMITH_API_URL", "http://fs/api/v1/")
    monkeypatch.setenv("OPENSMITH_SERVER_KEYS", "ser.a")
    monkeypatch.setenv("OPENSMITH_PORT", "9123")
    registry = Registry([])
    monkeypatch.setattr(entry.Registry, "from_settings", classmethod(lambda cls, settings: registry))
    served: dict[str, Any] = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kw: served.update(app=app, **kw))
    entry.main()
    assert served["port"] == 9123
    assert served["app"].title == "OpenSmith"


def test_registry_from_settings_makes_one_source_per_key(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(api_url="http://fs/api/v1/", server_keys=["ser.a", "ser.b"])
    monkeypatch.setattr(
        sources,
        "fetch_environment_info",
        lambda s, key: EnvironmentInfo(name=key.upper(), client_key=key[4:], server_key=key),
    )
    created: list[EnvironmentInfo] = []

    class FakeFlagsmithSource:
        def __init__(self, settings: Settings, info: EnvironmentInfo) -> None:
            self.info = info
            created.append(info)

    monkeypatch.setattr(sources, "FlagsmithSource", FakeFlagsmithSource)
    registry = Registry.from_settings(settings)
    assert [info.client_key for info in created] == ["a", "b"]
    assert registry.find("b") is not None


def test_a_default_flag_from_the_sdk_counts_as_missing() -> None:
    client = MagicMock()
    client.get_identity_flags.return_value.get_flag.return_value = DefaultFlag(enabled=False, value=None)
    source = FlagsmithSource(
        Settings(api_url="http://fs/api/v1/", server_keys=["ser.a"]),
        EnvironmentInfo(name="P", client_key="c", server_key="ser.a"),
        client=client,
    )
    assert source.get_flag(SubjectContext(identifier="u", traits={}), "x") is None
    assert source.info.name == "P"
