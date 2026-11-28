"""The Flagsmith side: real SDK evaluation, and what is sent to Flagsmith.

Evaluation tests run the official Flagsmith Python SDK in offline mode on an
environment document exported from a real self-hosted Flagsmith (2.295.2), so
they check OpenSmith against Flagsmith's own engine with no network.
"""

from __future__ import annotations

from collections import Counter
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from flagsmith import Flagsmith
from flagsmith.offline_handlers import LocalFileHandler

from opensmith.config import Settings
from opensmith.mapping import FlagView, SubjectContext, to_ofrep_success
from opensmith.sources import EnvironmentInfo, FlagsmithSource, Registry, fetch_environment_info
from tests.conftest import FIXTURES

INFO = EnvironmentInfo(name="Production", client_key="test_client_key", server_key="ser.x")
SETTINGS = Settings(api_url="http://flagsmith.test/api/v1/", server_keys=["ser.x"])


@pytest.fixture(scope="module")
def offline() -> FlagsmithSource:
    client = Flagsmith(
        offline_mode=True,
        offline_handler=LocalFileHandler(str(FIXTURES / "environment_document.json")),
    )
    return FlagsmithSource(SETTINGS, INFO, client=client)


def subject(identifier: str | None = "user-1", **traits: Any) -> SubjectContext:
    return SubjectContext(identifier=identifier, traits=traits)


class TestEvaluationWithFlagsmithEngine:
    def test_plain_flags(self, offline: FlagsmithSource) -> None:
        banner = offline.get_flag(subject(), "free_shipping_banner")
        legacy = offline.get_flag(subject(), "legacy_search")
        assert banner is not None and banner.enabled and banner.value is None
        assert legacy is not None and not legacy.enabled

    def test_segment_override_applies_by_trait(self, offline: FlagsmithSource) -> None:
        india = offline.get_flag(subject(country="IN"), "discount_percent")
        elsewhere = offline.get_flag(subject(country="DE"), "discount_percent")
        assert india is not None and elsewhere is not None
        assert (india.value, to_ofrep_success(india)["reason"]) == (20, "TARGETING_MATCH")
        assert (elsewhere.value, to_ofrep_success(elsewhere)["reason"]) == (10, "STATIC")

    def test_json_value_becomes_object(self, offline: FlagsmithSource) -> None:
        flag = offline.get_flag(subject(), "ui_config")
        assert flag is not None
        assert to_ofrep_success(flag)["value"] == {"accent": "#2563eb", "showReviews": True, "maxItems": 12}

    def test_missing_flag_is_none(self, offline: FlagsmithSource) -> None:
        assert offline.get_flag(subject(), "does_not_exist") is None

    def test_experiment_split_is_sticky_and_roughly_even(self, offline: FlagsmithSource) -> None:
        seen = Counter()
        for i in range(400):
            flag = offline.get_flag(subject(f"user-{i}"), "checkout_cta")
            assert flag is not None
            again = offline.get_flag(subject(f"user-{i}"), "checkout_cta")
            assert again is not None and again.variant == flag.variant  # same user, same variant
            assert flag.experiment_id is not None and flag.in_experiment
            seen[flag.variant] += 1
        assert set(seen) == {"control", "green"}
        assert 150 < seen["green"] < 250

    def test_variant_value_matches_variant(self, offline: FlagsmithSource) -> None:
        for i in range(50):
            flag = offline.get_flag(subject(f"u{i}"), "checkout_cta")
            assert flag is not None
            assert flag.value == ("green" if flag.variant == "green" else "blue")

    def test_anonymous_gets_environment_default_and_no_variant(self, offline: FlagsmithSource) -> None:
        flag = offline.get_flag(subject(None), "checkout_cta")
        assert flag is not None
        assert flag.value == "blue"
        assert flag.variant is None

    def test_all_flags(self, offline: FlagsmithSource) -> None:
        names = {flag.name for flag in offline.all_flags(subject())}
        assert {"free_shipping_banner", "discount_percent", "checkout_cta", "ui_config"} <= names


class TestWhatIsSentToFlagsmith:
    def test_exposure_carries_variant_experiment_and_traits(self) -> None:
        client = MagicMock()
        source = FlagsmithSource(SETTINGS, INFO, client=client)
        flag = FlagView(
            name="checkout_cta", enabled=True, value="green", variant="green", experiment_id=2, in_experiment=True
        )
        source.track_exposure(subject("u1", country="IN"), flag)
        client.track_exposure_event.assert_called_once_with(
            feature_name="checkout_cta",
            identifier="u1",
            value="green",
            traits={"country": "IN"},
            metadata={"experiment_id": 2, "source": "opensmith"},
        )

    def test_event_is_passed_through(self) -> None:
        client = MagicMock()
        source = FlagsmithSource(SETTINGS, INFO, client=client)
        source.track_event("purchase", "u1", 10, {}, None)
        client.track_event.assert_called_once_with(
            event="purchase", identifier="u1", value=10, traits=None, metadata=None
        )

    def test_close_flushes_the_sdk(self) -> None:
        client = MagicMock()
        FlagsmithSource(SETTINGS, INFO, client=client).close()
        client.close.assert_called_once()


class TestEnvironmentInfo:
    def test_reads_name_and_client_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fake_get(url: str, headers: dict[str, str], timeout: float) -> httpx.Response:
            assert url == "http://flagsmith.test/api/v1/environment-document/"
            assert headers == {"X-Environment-Key": "ser.x"}
            return httpx.Response(200, json={"api_key": "client123", "name": "Prod"}, request=httpx.Request("GET", url))

        monkeypatch.setattr(httpx, "get", fake_get)
        info = fetch_environment_info(SETTINGS, "ser.x")
        assert info == EnvironmentInfo(name="Prod", client_key="client123", server_key="ser.x")
        assert info.accepts("client123") and info.accepts("ser.x") and not info.accepts("other")

    def test_rejected_key_explains_itself(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(httpx, "get", lambda url, **_: httpx.Response(401, request=httpx.Request("GET", url)))
        with pytest.raises(RuntimeError, match="OPENSMITH_SERVER_KEYS"):
            fetch_environment_info(SETTINGS, "ser.badkey")

    def test_registry_finds_by_key_and_closes_all(self) -> None:
        a, b = MagicMock(), MagicMock()
        a.info = INFO
        b.info = EnvironmentInfo(name="Staging", client_key="s", server_key="ser.s")
        registry = Registry([a, b])
        assert registry.find("s") is b
        assert registry.find("test_client_key") is a
        assert registry.find("zzz") is None
        registry.close()
        a.close.assert_called_once()
        b.close.assert_called_once()
