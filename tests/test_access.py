"""Flagsmith's own access settings, applied to apps that call with the public client-side key.

OpenSmith reads flags with a server-side key, so it must hide what Flagsmith would hide
from a client-side key: server-side-only flags, disabled flags when the environment hides
them, and client-sent traits when the environment does not allow them. It also sends each
experiment exposure once, not on every poll.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from flagsmith import Flagsmith

from opensmith.app import ExposureLog, create_app
from opensmith.config import Settings
from opensmith.mapping import ClientAccess, FlagView, SubjectContext, for_caller, is_visible
from opensmith.sources import EnvironmentInfo, FlagsmithSource, Registry, _AccessAwareFlagsmith
from tests.conftest import CLIENT_KEY, FIXTURES, SERVER_KEY, FakeSource, demo_flags

BODY = {"context": {"targetingKey": "user-1", "country": "IN"}}
CLIENT = {"Authorization": f"Bearer {CLIENT_KEY}"}
SERVER = {"Authorization": f"Bearer {SERVER_KEY}"}
UI_CONFIG_ID = demo_flags()["ui_config"].feature_id


def document() -> dict[str, Any]:
    return json.loads((FIXTURES / "environment_document.json").read_text())


def app_with(access: ClientAccess, **kwargs: Any) -> tuple[TestClient, FakeSource]:
    source = FakeSource(flags=demo_flags(), client_access=access)
    return TestClient(create_app(Registry([source]), **kwargs)), source


class TestReadingTheDocument:
    def test_defaults_of_the_demo_environment(self) -> None:
        assert ClientAccess.from_document(document()) == ClientAccess(loaded=True)

    def test_every_setting_is_read(self) -> None:
        doc = document()
        doc["allow_client_traits"] = False
        doc["hide_disabled_flags"] = True
        doc["project"]["server_key_only_feature_ids"] = [4, 9]
        doc["project"]["organisation"]["stop_serving_flags"] = True
        assert ClientAccess.from_document(doc) == ClientAccess(
            server_only_feature_ids=frozenset({4, 9}),
            allow_client_traits=False,
            hide_disabled_flags=True,
            stop_serving=True,
            loaded=True,
        )

    def test_environment_setting_wins_over_the_project(self) -> None:
        doc = document()
        doc["project"]["hide_disabled_flags"] = True
        doc["hide_disabled_flags"] = None  # environment does not set it: the project's applies
        assert ClientAccess.from_document(doc).hide_disabled_flags is True
        doc["hide_disabled_flags"] = False  # environment sets it: it wins
        assert ClientAccess.from_document(doc).hide_disabled_flags is False

    def test_missing_settings_mean_no_restriction(self) -> None:
        assert ClientAccess.from_document({}) == ClientAccess(loaded=True)

    def test_the_sdk_keeps_the_settings_of_each_download(self, monkeypatch: pytest.MonkeyPatch) -> None:
        doc = document()
        doc["project"]["server_key_only_feature_ids"] = [4]
        monkeypatch.setattr(Flagsmith, "_get_json_response", lambda self, url, method, body=None: doc)
        client = _AccessAwareFlagsmith.__new__(_AccessAwareFlagsmith)  # no threads, no network
        client._event_processor = None
        client.environment_url = "http://flagsmith.test/api/v1/environment-document/"
        client._get_json_response("http://flagsmith.test/api/v1/flags/", "GET")  # another call: ignored
        assert client.client_access == ClientAccess()
        client._get_json_response(client.environment_url, "GET")
        assert client.client_access.server_only_feature_ids == frozenset({4})

    def test_source_reports_the_settings(self) -> None:
        settings = Settings(api_url="http://flagsmith.test/api/v1/", server_keys=["ser.x"])
        info = EnvironmentInfo(name="Production", client_key="c", server_key="ser.x")

        class Client:
            client_access = ClientAccess(stop_serving=True)

        assert FlagsmithSource(settings, info, client=Client()).access().stop_serving  # type: ignore[arg-type]
        assert FlagsmithSource(settings, info, client=object()).access() == ClientAccess()  # type: ignore[arg-type]


class TestRules:
    flag = FlagView(name="f", enabled=True, value=None, feature_id=4)
    off = FlagView(name="g", enabled=False, value=None, feature_id=5)

    def test_server_only_flags_are_hidden_from_the_client_key_only(self) -> None:
        access = ClientAccess(server_only_feature_ids=frozenset({4}))
        assert not is_visible(self.flag, access, server_key=False)
        assert is_visible(self.flag, access, server_key=True)

    def test_hidden_disabled_flags_are_hidden_from_every_key(self) -> None:
        access = ClientAccess(hide_disabled_flags=True)
        assert not is_visible(self.off, access, server_key=False)
        assert not is_visible(self.off, access, server_key=True)
        assert is_visible(self.flag, access, server_key=False)

    def test_stop_serving_hides_everything(self) -> None:
        assert not is_visible(self.flag, ClientAccess(stop_serving=True), server_key=True)

    def test_client_traits_are_dropped_only_when_not_allowed(self) -> None:
        subject = SubjectContext(identifier="u", traits={"country": "IN"})
        closed = ClientAccess(allow_client_traits=False)
        assert for_caller(subject, closed, server_key=False).traits == {}
        assert for_caller(subject, closed, server_key=False).identifier == "u"
        assert for_caller(subject, closed, server_key=True) == subject
        assert for_caller(subject, ClientAccess(), server_key=False) == subject


class TestServerOnlyFlags:
    access = ClientAccess(server_only_feature_ids=frozenset({UI_CONFIG_ID or 0}))

    def test_client_key_cannot_read_a_server_only_flag(self) -> None:
        client, _ = app_with(self.access)
        response = client.post("/ofrep/v1/evaluate/flags/ui_config", json=BODY, headers=CLIENT)
        assert response.status_code == 404
        assert response.json()["errorCode"] == "FLAG_NOT_FOUND"
        keys = [f["key"] for f in client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT).json()["flags"]]
        assert "ui_config" not in keys
        assert "checkout_cta" in keys

    def test_server_key_still_reads_it(self) -> None:
        client, _ = app_with(self.access)
        assert client.post("/ofrep/v1/evaluate/flags/ui_config", json=BODY, headers=SERVER).status_code == 200
        same_site = {"Origin": "http://testserver"}  # OpenSmith's own /docs page
        assert (
            client.post("/ofrep/v1/evaluate/flags/ui_config", json=BODY, headers={**SERVER, **same_site}).status_code
            == 200
        )
        keys = [f["key"] for f in client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=SERVER).json()["flags"]]
        assert "ui_config" in keys


class TestHiddenDisabledFlags:
    def test_disabled_flags_disappear(self) -> None:
        client, _ = app_with(ClientAccess(hide_disabled_flags=True))
        assert client.post("/ofrep/v1/evaluate/flags/legacy_search", json=BODY, headers=CLIENT).status_code == 404
        keys = [f["key"] for f in client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT).json()["flags"]]
        assert "legacy_search" not in keys
        assert "maintenance_notice" not in keys
        assert "free_shipping_banner" in keys

    def test_stop_serving_returns_no_flags(self) -> None:
        client, _ = app_with(ClientAccess(stop_serving=True))
        assert client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT).json()["flags"] == []


class TestClientTraits:
    def test_traits_are_ignored_when_the_environment_forbids_them(self) -> None:
        client, source = app_with(ClientAccess(allow_client_traits=False))
        client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=CLIENT)
        client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT)
        assert [s.traits for s in source.subjects] == [{}, {}]
        assert {s.identifier for s in source.subjects} == {"user-1"}

    def test_server_key_traits_are_kept(self) -> None:
        client, source = app_with(ClientAccess(allow_client_traits=False))
        client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=SERVER)
        assert source.subjects[-1].traits == {"country": "IN"}

    def test_track_drops_client_traits_too(self) -> None:
        client, source = app_with(ClientAccess(allow_client_traits=False))
        event = {"event": "purchase", "targetingKey": "user-1", "traits": {"country": "IN"}}
        assert client.post("/opensmith/v1/track", json=event, headers=CLIENT).status_code == 202
        assert client.post("/opensmith/v1/track", json=event, headers=SERVER).status_code == 202
        assert [e["traits"] for e in source.events] == [{}, {"country": "IN"}]


class TestExposureOnce:
    def test_polling_sends_one_exposure(self) -> None:
        client, source = app_with(ClientAccess())
        for _ in range(5):
            client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT)
            client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers=CLIENT)
        assert [flag.name for _, flag in source.exposures] == ["checkout_cta"]

    def test_304_polls_send_no_repeat_exposure(self) -> None:
        client, source = app_with(ClientAccess())
        first = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT)
        for _ in range(3):
            again = client.post(
                "/ofrep/v1/evaluate/flags", json=BODY, headers={**CLIENT, "If-None-Match": first.headers["etag"]}
            )
            assert again.status_code == 304
        assert len(source.exposures) == 1

    def test_a_new_visitor_behind_a_304_is_still_exposed(self) -> None:
        """The ETag holds no identity: another visitor with the same answers gets a 304, and must
        still be recorded (a new login on the same browser, for example)."""
        client, source = app_with(ClientAccess())
        first = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT)
        other = {"context": {"targetingKey": "user-2", "country": "IN"}}
        again = client.post(
            "/ofrep/v1/evaluate/flags", json=other, headers={**CLIENT, "If-None-Match": first.headers["etag"]}
        )
        assert again.status_code == 304
        assert [s.identifier for s, _ in source.exposures] == ["user-1", "user-2"]

    def test_a_failed_send_is_retried_on_the_next_request(self) -> None:
        source = FakeSource(flags=demo_flags())
        calls = []

        def flaky(subject: SubjectContext, flag: FlagView) -> None:
            calls.append(flag.name)
            if len(calls) == 1:
                raise RuntimeError("event processor down")
            source.exposures.append((subject, flag))

        source.track_exposure = flaky  # type: ignore[method-assign]
        client = TestClient(create_app(Registry([source])))
        for _ in range(2):
            client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers=CLIENT)
        assert calls == ["checkout_cta", "checkout_cta"]
        assert len(source.exposures) == 1

    def test_environments_are_told_apart_by_key_not_name(self) -> None:
        """Every Flagsmith project has a "Production": two of them must not share exposures."""
        from opensmith.sources import EnvironmentInfo as Info

        a = FakeSource(flags=demo_flags(), info=Info(name="Production", client_key="key_a", server_key="ser.a"))
        b = FakeSource(flags=demo_flags(), info=Info(name="Production", client_key="key_b", server_key="ser.b"))
        client = TestClient(create_app(Registry([a, b])))
        for key in ("key_a", "key_b"):
            client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers={"X-API-Key": key})
        assert (len(a.exposures), len(b.exposures)) == (1, 1)

    def test_each_identity_is_exposed(self) -> None:
        client, source = app_with(ClientAccess())
        for user in ("a", "b", "a"):
            client.post(
                "/ofrep/v1/evaluate/flags/checkout_cta", json={"context": {"targetingKey": user}}, headers=CLIENT
            )
        assert [s.identifier for s, _ in source.exposures] == ["a", "b"]

    def test_window_zero_sends_every_exposure(self) -> None:
        client, source = app_with(ClientAccess(), exposure_log=ExposureLog(window_seconds=0))
        for _ in range(3):
            client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers=CLIENT)
        assert len(source.exposures) == 3


class TestExposureLog:
    flag = demo_flags()["checkout_cta"]
    user = SubjectContext(identifier="u", traits={})

    def test_sends_again_after_the_window(self) -> None:
        now = [100.0]
        log = ExposureLog(window_seconds=60, clock=lambda: now[0])
        assert log.is_new("Production", self.user, self.flag)
        now[0] = 159.0
        assert not log.is_new("Production", self.user, self.flag)
        now[0] = 161.0
        assert log.is_new("Production", self.user, self.flag)

    def test_environments_and_variants_are_separate(self) -> None:
        log = ExposureLog(window_seconds=60)
        other_variant = FlagView(**{**self.flag.__dict__, "variant": "control"})
        assert log.is_new("Production", self.user, self.flag)
        assert log.is_new("Staging", self.user, self.flag)
        assert log.is_new("Production", self.user, other_variant)

    def test_a_new_experiment_on_the_same_flag_counts_the_visitor_again(self) -> None:
        log = ExposureLog(window_seconds=60)
        assert self.flag.experiment_id is not None
        restarted = FlagView(**{**self.flag.__dict__, "experiment_id": self.flag.experiment_id + 1})
        assert log.is_new("Production", self.user, self.flag)
        assert not log.is_new("Production", self.user, self.flag)
        assert log.is_new("Production", self.user, restarted)

    def test_memory_is_bounded(self) -> None:
        log = ExposureLog(window_seconds=60, max_entries=2)
        users = [SubjectContext(identifier=str(i), traits={}) for i in range(3)]
        for user in users:
            assert log.is_new("Production", user, self.flag)
        assert log.is_new("Production", users[0], self.flag)  # the oldest was forgotten
        assert not log.is_new("Production", users[2], self.flag)


class TestMetadataDetail:
    def test_client_key_gets_no_segment_reason_or_experiment_name(self) -> None:
        client, _ = app_with(ClientAccess())
        meta = client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=CLIENT).json()["metadata"]
        assert "segment" not in meta and "flagsmithReason" not in meta
        cta = client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers=CLIENT).json()["metadata"]
        assert cta == {"source": "flagsmith", "flagsmithFeatureId": 6, "experimentId": 7, "inExperiment": True}
        bulk = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=CLIENT).json()["flags"]
        assert all(
            "segment" not in f.get("metadata", {}) and "experimentName" not in f.get("metadata", {}) for f in bulk
        )

    def test_server_key_gets_the_details(self) -> None:
        client, _ = app_with(ClientAccess())
        meta = client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=SERVER).json()["metadata"]
        assert meta["segment"] == "india" and meta["flagsmithReason"].startswith("TARGETING_MATCH")
        cta = client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers=SERVER).json()["metadata"]
        assert cta["experimentName"] == "Green checkout button"

    def test_hide_sensitive_data_hides_them_from_every_key(self) -> None:
        client, _ = app_with(ClientAccess(hide_sensitive_data=True))
        meta = client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=SERVER).json()["metadata"]
        assert "segment" not in meta and "flagsmithReason" not in meta

    def test_the_setting_is_read_from_the_document(self) -> None:
        doc = document()
        doc["hide_sensitive_data"] = True
        assert ClientAccess.from_document(doc).hide_sensitive_data


class TestLimits:
    def test_oversized_identity_and_traits_are_refused(self) -> None:
        client, source = app_with(ClientAccess())
        cases = [
            {"context": {"targetingKey": "x" * 2001}},
            {"context": {"targetingKey": "u", **{f"t{i}": i for i in range(101)}}},
            {"context": {"targetingKey": "u", "k" * 201: 1}},
            {"context": {"targetingKey": "u", "note": "x" * 2001}},
        ]
        for body in cases:
            response = client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=body, headers=CLIENT)
            assert response.status_code == 400, body
            assert response.json()["errorCode"] == "INVALID_CONTEXT"
        assert source.exposures == []

    def test_track_refuses_what_could_spoil_a_batch_of_events(self) -> None:
        client, source = app_with(ClientAccess())
        bad = [
            {"event": "e" * 201, "targetingKey": "u"},
            {"event": "purchase", "targetingKey": "u" * 2001},
            {"event": "purchase", "targetingKey": "u", "metadata": {"nested": {"a": 1}}},
            {"event": "purchase", "targetingKey": "u", "metadata": {f"k{i}": i for i in range(51)}},
            {"event": "purchase", "targetingKey": "u", "metadata": {"s": "x" * 2001}},
            {"event": "purchase", "targetingKey": "u", "traits": {f"t{i}": i for i in range(101)}},
        ]
        for body in bad:
            response = client.post("/opensmith/v1/track", json=body, headers=CLIENT)
            assert response.status_code == 400, body
        good = {"event": "purchase", "targetingKey": "u", "value": 49, "metadata": {"order": "A-1", "items": 2}}
        assert client.post("/opensmith/v1/track", json=good, headers=CLIENT).status_code == 202
        assert len(source.events) == 1


class TestSdkHooks:
    """OpenSmith relies on two internals of the Flagsmith SDK; fail loudly if an SDK update changes them."""

    def test_the_document_is_downloaded_through_get_json_response(self) -> None:
        import inspect

        source = inspect.getsource(Flagsmith.update_environment)
        assert "self._get_json_response(" in source and "self.environment_url" in source

    def test_local_evaluation_attribute_exists(self) -> None:
        from flagsmith.offline_handlers import LocalFileHandler

        sdk = Flagsmith(
            offline_mode=True, offline_handler=LocalFileHandler(str(FIXTURES / "environment_document.json"))
        )
        assert getattr(sdk, "_local_evaluation", None) is not None

    def test_keys_are_compared_in_constant_time(self) -> None:
        import inspect

        from opensmith import sources

        assert "compare_digest" in inspect.getsource(sources._same)


class TestApiDocs:
    def test_docs_can_send_a_key_and_a_body(self) -> None:
        client, _ = app_with(ClientAccess())
        schema = client.get("/openapi.json").json()
        assert {"BearerAuth", "ApiKeyAuth"} <= schema["components"]["securitySchemes"].keys()
        for path in ("/ofrep/v1/evaluate/flags/{key}", "/ofrep/v1/evaluate/flags", "/opensmith/v1/track"):
            post = schema["paths"][path]["post"]
            assert post["security"] and "example" in post["requestBody"]["content"]["application/json"]["schema"]
        assert client.get("/openapi.json").json() == schema  # built once


class TestStaleAndRevoked:
    def _source(self, client: Any, max_staleness: float = 0) -> FlagsmithSource:
        settings = Settings(
            api_url="http://flagsmith.test/api/v1/", server_keys=["ser.x"], max_staleness_seconds=max_staleness
        )
        info = EnvironmentInfo(name="Production", client_key="c", server_key="ser.x")
        return FlagsmithSource(settings, info, client=client)

    def test_a_revoked_server_key_makes_the_environment_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import requests
        from flagsmith.exceptions import FlagsmithAPIError

        response = requests.Response()
        response.status_code = 401

        def refuse(self: Any, url: str, method: str, body: Any = None) -> Any:
            raise FlagsmithAPIError("Unable to get valid response") from requests.HTTPError(response=response)

        monkeypatch.setattr(Flagsmith, "_get_json_response", refuse)
        sdk = _AccessAwareFlagsmith.__new__(_AccessAwareFlagsmith)
        sdk._event_processor = None
        sdk.environment_url = "http://flagsmith.test/api/v1/environment-document/"
        sdk._local_evaluation = object()
        sdk.client_access = ClientAccess(loaded=True)
        source = self._source(sdk)
        assert source.ready()
        with pytest.raises(FlagsmithAPIError):
            sdk._get_json_response(sdk.environment_url, "GET")
        assert sdk.key_rejected and not source.ready()

    def test_other_failures_keep_serving_the_last_document(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from flagsmith.exceptions import FlagsmithAPIError

        def down(self: Any, url: str, method: str, body: Any = None) -> Any:
            raise FlagsmithAPIError("Flagsmith is down")

        monkeypatch.setattr(Flagsmith, "_get_json_response", down)
        sdk = _AccessAwareFlagsmith.__new__(_AccessAwareFlagsmith)
        sdk._event_processor = None
        sdk.environment_url = "http://flagsmith.test/api/v1/environment-document/"
        with pytest.raises(FlagsmithAPIError):
            sdk._get_json_response(sdk.environment_url, "GET")
        assert not sdk.key_rejected

    def test_a_document_older_than_the_limit_is_not_served(self) -> None:
        import time

        class Client:
            _local_evaluation = object()
            client_access = ClientAccess(loaded=True)
            document_at = time.monotonic() - 20

        client = Client()
        assert not self._source(client, max_staleness=10).ready()
        assert self._source(client, max_staleness=0).ready(), "no limit by default"
        client.document_at = time.monotonic() - 5
        assert self._source(client, max_staleness=10).ready()

    def test_the_server_key_is_refused_from_a_browser(self) -> None:
        client, _ = app_with(ClientAccess())
        browser = {"Origin": "https://shop.example"}
        refused = client.post("/ofrep/v1/evaluate/flags/ui_config", json=BODY, headers={**SERVER, **browser})
        assert refused.status_code == 403
        assert (
            client.post("/ofrep/v1/evaluate/flags/ui_config", json=BODY, headers={**CLIENT, **browser}).status_code
            == 200
        )
        assert client.post("/ofrep/v1/evaluate/flags/ui_config", json=BODY, headers=SERVER).status_code == 200
        same_site = {"Origin": "http://testserver"}  # OpenSmith's own /docs page
        assert (
            client.post("/ofrep/v1/evaluate/flags/ui_config", json=BODY, headers={**SERVER, **same_site}).status_code
            == 200
        )

    def test_the_limit_is_a_setting(self) -> None:
        env = {"FLAGSMITH_API_URL": "http://x/api/v1/", "OPENSMITH_SERVER_KEYS": "ser.a"}
        assert Settings.from_env(env).max_staleness_seconds == 0
        assert Settings.from_env({**env, "OPENSMITH_MAX_STALENESS_SECONDS": "120"}).max_staleness_seconds == 120
