"""The HTTP API, end to end, over a fake Flagsmith environment."""

from __future__ import annotations

from fastapi.testclient import TestClient

from opensmith.app import create_app
from opensmith.sources import Registry
from tests.conftest import CLIENT_KEY, SERVER_KEY, FakeSource, demo_flags

BODY = {"context": {"targetingKey": "user-1", "country": "IN"}}


class TestAuth:
    def test_missing_key_is_401(self, client: TestClient) -> None:
        assert client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY).status_code == 401

    def test_unknown_key_is_403(self, client: TestClient) -> None:
        response = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers={"X-API-Key": "nope"})
        assert response.status_code == 403

    def test_bearer_x_api_key_and_server_key_all_work(self, client: TestClient) -> None:
        for headers in (
            {"Authorization": f"Bearer {CLIENT_KEY}"},
            {"X-API-Key": CLIENT_KEY},
            {"Authorization": f"Bearer {SERVER_KEY}"},
        ):
            assert client.post("/ofrep/v1/evaluate/flags/legacy_search", json=BODY, headers=headers).status_code == 200

    def test_key_selects_the_environment(self) -> None:
        from opensmith.mapping import FlagView
        from opensmith.sources import EnvironmentInfo

        prod = FakeSource(flags=demo_flags())
        staging = FakeSource(
            flags={"only_in_staging": FlagView(name="only_in_staging", enabled=True, value=None)},
            info=EnvironmentInfo(name="Staging", client_key="staging_key", server_key="ser.staging"),
        )
        client = TestClient(create_app(Registry([prod, staging])))
        found = client.post("/ofrep/v1/evaluate/flags/only_in_staging", json=BODY, headers={"X-API-Key": "staging_key"})
        missing = client.post("/ofrep/v1/evaluate/flags/only_in_staging", json=BODY, headers={"X-API-Key": CLIENT_KEY})
        assert found.status_code == 200
        assert missing.status_code == 404


class TestSingleEvaluation:
    def test_flag_is_evaluated_for_the_subject(
        self, client: TestClient, source: FakeSource, auth: dict[str, str]
    ) -> None:
        response = client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=auth)
        assert response.status_code == 200
        assert response.json()["value"] == 20
        assert source.subjects[-1].identifier == "user-1"
        assert source.subjects[-1].traits == {"country": "IN"}

    def test_unknown_flag_is_404_flag_not_found(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags/nope", json=BODY, headers=auth)
        assert response.status_code == 404
        assert response.json() == {
            "key": "nope",
            "errorCode": "FLAG_NOT_FOUND",
            "errorDetails": "Flag 'nope' was not found in this Flagsmith environment",
        }

    def test_bad_json_is_parse_error(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags/x", content=b"{oops", headers=auth)
        assert response.status_code == 400
        assert response.json()["errorCode"] == "PARSE_ERROR"
        assert response.json()["key"] == "x"

    def test_bad_context_is_invalid_context(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags/x", json={"context": {"targetingKey": 1}}, headers=auth)
        assert response.status_code == 400
        assert response.json()["errorCode"] == "INVALID_CONTEXT"

    def test_experiment_flag_records_one_exposure(
        self, client: TestClient, source: FakeSource, auth: dict[str, str]
    ) -> None:
        client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers=auth)
        assert [(s.identifier, f.name, f.variant) for s, f in source.exposures] == [("user-1", "checkout_cta", "green")]

    def test_other_flags_record_no_exposure(self, client: TestClient, source: FakeSource, auth: dict[str, str]) -> None:
        client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=auth)
        assert source.exposures == []

    def test_anonymous_evaluation_records_no_exposure(
        self, client: TestClient, source: FakeSource, auth: dict[str, str]
    ) -> None:
        client.post("/ofrep/v1/evaluate/flags/checkout_cta", json={"context": {}}, headers=auth)
        assert source.exposures == []

    def test_tracking_failure_never_breaks_evaluation(self, source: FakeSource, auth: dict[str, str]) -> None:
        def broken(*_: object) -> None:
            raise RuntimeError("events API down")

        source.track_exposure = broken  # type: ignore[method-assign]
        client = TestClient(create_app(Registry([source])))
        response = client.post("/ofrep/v1/evaluate/flags/checkout_cta", json=BODY, headers=auth)
        assert response.status_code == 200
        assert response.json()["value"] == "green"


class TestBulkEvaluation:
    def test_returns_every_flag_sorted_with_an_etag(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=auth)
        assert response.status_code == 200
        keys = [flag["key"] for flag in response.json()["flags"]]
        assert keys == sorted(demo_flags())
        assert response.json()["metadata"] == {"environment": "Test", "source": "opensmith"}
        assert response.headers["etag"].startswith('"')

    def test_same_etag_gives_304_with_no_body(self, client: TestClient, auth: dict[str, str]) -> None:
        etag = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=auth).headers["etag"]
        again = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers={**auth, "If-None-Match": etag})
        assert again.status_code == 304
        assert again.content == b""
        assert again.headers["etag"] == etag

    def test_changed_flags_change_the_etag(self, source: FakeSource, auth: dict[str, str]) -> None:
        from opensmith.mapping import FlagView

        client = TestClient(create_app(Registry([source])))
        before = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=auth).headers["etag"]
        source.flags["legacy_search"] = FlagView(name="legacy_search", enabled=True, value=None)
        after = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers={**auth, "If-None-Match": before})
        assert after.status_code == 200
        assert after.headers["etag"] != before

    def test_different_context_gets_a_different_answer_and_etag(self, source: FakeSource, auth: dict[str, str]) -> None:
        client = TestClient(create_app(Registry([source])))
        one = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=auth)
        source.flags["discount_percent"] = source.flags["discount_percent"].__class__(
            name="discount_percent", enabled=True, value=10, reason="DEFAULT"
        )
        two = client.post("/ofrep/v1/evaluate/flags", json={"context": {"targetingKey": "u2"}}, headers=auth)
        assert one.headers["etag"] != two.headers["etag"]

    def test_bulk_records_exposures_by_default(
        self, client: TestClient, source: FakeSource, auth: dict[str, str]
    ) -> None:
        client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=auth)
        assert [f.name for _, f in source.exposures] == ["checkout_cta"]

    def test_bulk_exposures_can_be_switched_off(self, source: FakeSource, auth: dict[str, str]) -> None:
        client = TestClient(create_app(Registry([source]), expose_on_bulk=False))
        client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=auth)
        assert source.exposures == []

    def test_bad_body_is_400_without_key(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags", json={"nope": 1}, headers=auth)
        assert response.status_code == 400
        assert response.json()["errorCode"] == "INVALID_CONTEXT"
        assert "key" not in response.json()

    def test_bulk_bad_json_is_parse_error(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags", content=b"not json", headers=auth)
        assert response.json()["errorCode"] == "PARSE_ERROR"


class TestTrack:
    def test_conversion_is_passed_to_flagsmith(
        self, client: TestClient, source: FakeSource, auth: dict[str, str]
    ) -> None:
        response = client.post(
            "/opensmith/v1/track",
            json={"event": "purchase", "targetingKey": "user-1", "value": 49.5, "traits": {"country": "IN", "x": {}}},
            headers=auth,
        )
        assert response.status_code == 202
        assert source.events == [
            {"event": "purchase", "identifier": "user-1", "value": 49.5, "traits": {"country": "IN"}, "metadata": None}
        ]

    def test_targeting_key_is_required(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/opensmith/v1/track", json={"event": "purchase"}, headers=auth)
        assert response.status_code == 400
        assert response.json()["errorCode"] == "TARGETING_KEY_MISSING"

    def test_reserved_and_empty_names_are_rejected(self, client: TestClient, auth: dict[str, str]) -> None:
        for event in ("$flag_exposure", "", "  ", None, 5):
            response = client.post("/opensmith/v1/track", json={"event": event, "targetingKey": "u"}, headers=auth)
            assert response.status_code == 400, event

    def test_bad_value_traits_metadata_and_body(self, client: TestClient, auth: dict[str, str]) -> None:
        bad = [
            {"event": "e", "targetingKey": "u", "value": {"a": 1}},
            {"event": "e", "targetingKey": "u", "traits": []},
            {"event": "e", "targetingKey": "u", "metadata": "x"},
        ]
        for body in bad:
            assert client.post("/opensmith/v1/track", json=body, headers=auth).status_code == 400
        assert client.post("/opensmith/v1/track", json=[1], headers=auth).status_code == 400
        assert client.post("/opensmith/v1/track", content=b"{", headers=auth).json()["errorCode"] == "PARSE_ERROR"

    def test_needs_auth(self, client: TestClient) -> None:
        assert client.post("/opensmith/v1/track", json={"event": "e", "targetingKey": "u"}).status_code == 401


class TestMisc:
    def test_health_lists_environments(self, client: TestClient) -> None:
        assert client.get("/health").json()["environments"] == ["Test"]

    def test_cors_preflight_allows_browser_providers(self, client: TestClient) -> None:
        response = client.options(
            "/ofrep/v1/evaluate/flags",
            headers={
                "Origin": "http://shop.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type,if-none-match",
            },
        )
        assert response.status_code == 200
        assert "authorization" in response.headers["access-control-allow-headers"].lower()

    def test_etag_is_exposed_to_browsers(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers={**auth, "Origin": "http://shop.example"})
        assert "etag" in response.headers["access-control-expose-headers"].lower()

    def test_shutdown_closes_sources(self, source: FakeSource) -> None:
        with TestClient(create_app(Registry([source]))):
            pass
        assert source.closed
