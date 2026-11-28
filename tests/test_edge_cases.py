"""Edge cases: bad numbers and names, oversized or broken requests, readiness, engine errors and start-up failures."""

from __future__ import annotations

import math
from typing import Any

import pytest
from fastapi.testclient import TestClient

from opensmith import __main__ as entry
from opensmith.app import create_app
from opensmith.config import Settings
from opensmith.mapping import (
    FlagView,
    SubjectContext,
    is_exposure,
    loads_strict,
    parse_context,
    to_ofrep_result,
    typed_value,
)
from opensmith.sources import EnvironmentInfo, FlagsmithSource, Registry
from tests.conftest import FakeSource, demo_flags
from tests.test_contract import BULK, SINGLE, validator_for

BODY = {"context": {"targetingKey": "u1"}}
BROKEN = FlagView(
    name="loop_flag",
    enabled=True,
    value="x",
    variant="v",
    reason="ERROR; code=CIRCULAR_DEPENDENCY",
    experiment_id=1,
    in_experiment=True,
)


class TestNonFiniteNumbers:
    @pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
    def test_strict_json_rejects_them(self, token: str) -> None:
        with pytest.raises(ValueError):
            loads_strict('{"a": ' + token + "}")

    def test_context_drops_non_finite_traits(self) -> None:
        subject = parse_context({"context": {"targetingKey": "u", "a": math.nan, "b": math.inf, "c": 1.5}})
        assert subject.traits == {"c": 1.5}

    def test_flag_value_with_nan_stays_a_string(self) -> None:
        assert typed_value('{"ratio": NaN}') == '{"ratio": NaN}'

    def test_request_with_nan_is_a_parse_error(self, client: TestClient, auth: dict[str, str]) -> None:
        for path in ("/ofrep/v1/evaluate/flags/discount_percent", "/ofrep/v1/evaluate/flags", "/opensmith/v1/track"):
            response = client.post(path, content=b'{"context": {"targetingKey": "u", "x": NaN}}', headers=auth)
            assert response.status_code == 400, path
            assert response.json()["errorCode"] == "PARSE_ERROR"


class TestTrackNames:
    def test_reserved_name_after_whitespace_is_rejected(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/opensmith/v1/track", json={"event": " $purchase", "targetingKey": "u"}, headers=auth)
        assert response.status_code == 400

    def test_event_name_is_trimmed(self, client: TestClient, source: FakeSource, auth: dict[str, str]) -> None:
        client.post("/opensmith/v1/track", json={"event": "  purchase ", "targetingKey": "u"}, headers=auth)
        assert source.events[-1]["event"] == "purchase"

    def test_sdk_refusal_is_a_400_not_a_500(self, source: FakeSource, auth: dict[str, str]) -> None:
        def refuse(*_: Any) -> None:
            raise ValueError("not allowed by the SDK")

        source.track_event = refuse  # type: ignore[method-assign]
        client = TestClient(create_app(Registry([source])))
        response = client.post("/opensmith/v1/track", json={"event": "e", "targetingKey": "u"}, headers=auth)
        assert response.status_code == 400
        assert "not allowed" in response.json()["errorDetails"]


class TestErrorsAreJson:
    def test_unexpected_error_is_ofrep_json_500(self, source: FakeSource, auth: dict[str, str]) -> None:
        def boom(*_: Any) -> None:
            raise RuntimeError("Flagsmith exploded")

        source.get_flag = boom  # type: ignore[method-assign,assignment]
        client = TestClient(create_app(Registry([source])), raise_server_exceptions=False)
        response = client.post("/ofrep/v1/evaluate/flags/x", json=BODY, headers=auth)
        assert response.status_code == 500
        assert response.headers["content-type"].startswith("application/json")
        assert "errorDetails" in response.json()


class TestReadiness:
    def test_not_ready_gives_503_and_health_says_loading(self, source: FakeSource, auth: dict[str, str]) -> None:
        source.is_ready = False
        client = TestClient(create_app(Registry([source])))
        response = client.post("/ofrep/v1/evaluate/flags/discount_percent", json=BODY, headers=auth)
        assert response.status_code == 503
        assert response.headers["retry-after"] == "5"
        health = client.get("/health")
        assert health.status_code == 503
        assert health.json()["status"] == "loading"
        assert health.json()["waitingFor"] == ["Test"]

    def test_flagsmith_source_ready_follows_the_sdk_document(self) -> None:
        from opensmith.mapping import ClientAccess

        class Client:
            _local_evaluation: object | None = None
            client_access = ClientAccess()

        settings = Settings(api_url="http://fs/api/v1/", server_keys=["ser.a"])
        info = EnvironmentInfo(name="P", client_key="c", server_key="ser.a")
        client = Client()
        source = FlagsmithSource(settings, info, client=client)  # type: ignore[arg-type]
        assert not source.ready()
        client._local_evaluation = object()
        assert not source.ready(), "no access settings read yet: stay unavailable (fail closed)"
        client.client_access = ClientAccess(loaded=True)
        assert source.ready()


class TestEngineErrors:
    def test_broken_flag_is_a_failure_and_not_an_exposure(self) -> None:
        assert to_ofrep_result(BROKEN)["errorCode"] == "GENERAL"
        assert not is_exposure(BROKEN, SubjectContext(identifier="u", traits={}))

    def test_single_and_bulk_report_it_per_the_spec(self, auth: dict[str, str]) -> None:
        source = FakeSource(flags={**demo_flags(), "loop_flag": BROKEN})
        client = TestClient(create_app(Registry([source])))
        single = client.post("/ofrep/v1/evaluate/flags/loop_flag", json=BODY, headers=auth)
        assert single.status_code == 400
        validator_for(SINGLE, 400).validate(single.json())
        bulk = client.post("/ofrep/v1/evaluate/flags", json=BODY, headers=auth)
        validator_for(BULK, 200).validate(bulk.json())
        assert next(f for f in bulk.json()["flags"] if f["key"] == "loop_flag")["errorCode"] == "GENERAL"
        assert all(f.name != "loop_flag" for _, f in source.exposures)


class TestSettingsAndStartup:
    @pytest.mark.parametrize("value", ["0", "-1", "inf", "abc", "nan"])
    @pytest.mark.parametrize("name", ["OPENSMITH_REFRESH_SECONDS", "OPENSMITH_EVENTS_FLUSH_SECONDS"])
    def test_intervals_must_be_positive_numbers(self, name: str, value: str) -> None:
        env = {"FLAGSMITH_API_URL": "http://x/api/v1/", "OPENSMITH_SERVER_KEYS": "ser.a", name: value}
        with pytest.raises(ValueError, match=name):
            Settings.from_env(env)

    def test_unreachable_flagsmith_exits_with_a_message(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("FLAGSMITH_API_URL", "http://fs/api/v1/")
        monkeypatch.setenv("OPENSMITH_SERVER_KEYS", "ser.a")

        def fail(cls: type, settings: Settings) -> Registry:
            raise RuntimeError("Flagsmith rejected server key ser.a")

        monkeypatch.setattr(entry.Registry, "from_settings", classmethod(fail))
        with pytest.raises(SystemExit) as exit_info:
            entry.main()
        assert exit_info.value.code == 2
        assert "rejected server key" in capsys.readouterr().err

    def test_started_sources_are_closed_when_a_later_key_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from opensmith import sources

        started: list[Any] = []

        class Started:
            def __init__(self, settings: Settings, info: EnvironmentInfo) -> None:
                self.info, self.closed = info, False
                started.append(self)

            def close(self) -> None:
                self.closed = True

        def info_for(settings: Settings, key: str) -> EnvironmentInfo:
            if key == "ser.bad":
                raise RuntimeError("rejected")
            return EnvironmentInfo(name=key, client_key=key, server_key=key)

        monkeypatch.setattr(sources, "fetch_environment_info", info_for)
        monkeypatch.setattr(sources, "FlagsmithSource", Started)
        with pytest.raises(RuntimeError):
            Registry.from_settings(Settings(api_url="http://fs/api/v1/", server_keys=["ser.good", "ser.bad"]))
        assert [s.closed for s in started] == [True]


class TestSecondReviewPass:
    """Findings of the second code-review pass."""

    @pytest.mark.parametrize("number", ["1e400", "-1e400"])
    def test_out_of_range_numbers_are_rejected(self, number: str) -> None:
        with pytest.raises(ValueError):
            loads_strict('{"a": ' + number + "}")

    def test_flag_value_with_huge_number_stays_a_string(self) -> None:
        assert typed_value('{"a": 1e400}') == '{"a": 1e400}'

    def test_track_metadata_with_huge_number_is_a_parse_error(self, client: TestClient, auth: dict[str, str]) -> None:
        body = b'{"event": "e", "targetingKey": "u", "metadata": {"x": 1e400}}'
        response = client.post("/opensmith/v1/track", content=body, headers=auth)
        assert response.status_code == 400
        assert response.json()["errorCode"] == "PARSE_ERROR"

    @pytest.mark.parametrize(
        "response_kwargs",
        [{"text": "<!doctype html><html></html>"}, {"json": {"no_api_key": True}}, {"json": ["a", "list"]}],
    )
    def test_wrong_api_url_gives_a_clear_error(self, monkeypatch: pytest.MonkeyPatch, response_kwargs: Any) -> None:
        import httpx

        from opensmith.sources import fetch_environment_info

        monkeypatch.setattr(
            httpx, "get", lambda url, **_: httpx.Response(200, request=httpx.Request("GET", url), **response_kwargs)
        )
        with pytest.raises(RuntimeError, match="FLAGSMITH_API_URL"):
            fetch_environment_info(Settings(api_url="http://fs/", server_keys=["ser.a"]), "ser.a")

    def test_invalid_url_exits_with_a_message(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        import httpx

        monkeypatch.setenv("FLAGSMITH_API_URL", "http://fs/api/v1/")
        monkeypatch.setenv("OPENSMITH_SERVER_KEYS", "ser.a")

        def fail(cls: type, settings: Settings) -> Registry:
            raise httpx.InvalidURL("bad url")

        monkeypatch.setattr(entry.Registry, "from_settings", classmethod(fail))
        with pytest.raises(SystemExit) as exit_info:
            entry.main()
        assert exit_info.value.code == 2
        assert "opensmith:" in capsys.readouterr().err

    def test_unexpected_500_still_has_cors_headers(self, source: FakeSource, auth: dict[str, str]) -> None:
        def boom(*_: Any) -> None:
            raise RuntimeError("Flagsmith exploded")

        source.get_flag = boom  # type: ignore[method-assign,assignment]
        client = TestClient(create_app(Registry([source])), raise_server_exceptions=False)
        response = client.post(
            "/ofrep/v1/evaluate/flags/x", json=BODY, headers={**auth, "Origin": "http://shop.example"}
        )
        assert response.status_code == 500
        assert response.headers["access-control-allow-origin"] == "*"
        assert response.json() == {"errorDetails": "OpenSmith could not evaluate the request"}

    def test_blank_optional_numbers_use_defaults(self) -> None:
        settings = Settings.from_env(
            {
                "FLAGSMITH_API_URL": "http://x/api/v1/",
                "OPENSMITH_SERVER_KEYS": "ser.a",
                "OPENSMITH_REFRESH_SECONDS": "",
                "OPENSMITH_EVENTS_FLUSH_SECONDS": " ",
                "OPENSMITH_PORT": "",
            }
        )
        assert (settings.refresh_seconds, settings.events_flush_seconds, settings.port) == (10, 2, 8080)


class TestThirdReviewPass:
    """Findings of the third code-review pass."""

    DEEP = "[" * 100_000 + "]" * 100_000

    def test_deep_nesting_is_a_parse_error_not_a_500(self, client: TestClient, auth: dict[str, str]) -> None:
        body = ('{"context": ' + self.DEEP + "}").encode()
        # Under the size cap would be nicer, but 200 KB of brackets is over it: test the parser directly too.
        with pytest.raises(ValueError, match="nested too deeply"):
            loads_strict(self.DEEP)
        response = client.post("/ofrep/v1/evaluate/flags/x", content=body, headers=auth)
        assert response.status_code in (400, 413)

    def test_deep_nesting_under_the_size_cap_is_a_parse_error(self, client: TestClient, auth: dict[str, str]) -> None:
        depth = 30_000  # deep enough to exhaust the parser's recursion, still under the 64 KB cap
        body = ('{"context": {"a": ' + "[" * depth + "]" * depth + "}}").encode()
        assert len(body) < 64 * 1024
        response = client.post("/ofrep/v1/evaluate/flags/x", content=body, headers=auth)
        assert response.status_code == 400
        assert response.json()["errorCode"] == "PARSE_ERROR"

    def test_deeply_nested_flag_value_stays_a_string(self) -> None:
        value = '{"a": ' + self.DEEP + "}"
        assert typed_value(value) == value

    def test_large_body_is_refused_with_413(self, client: TestClient, auth: dict[str, str]) -> None:
        big = b'{"context": {"targetingKey": "u", "pad": "' + b"x" * 70_000 + b'"}}'
        response = client.post("/ofrep/v1/evaluate/flags", content=big, headers=auth)
        assert response.status_code == 413
        assert "errorDetails" in response.json()

    def test_large_chunked_body_is_refused_with_413(self, client: TestClient, auth: dict[str, str]) -> None:
        def chunks() -> Any:
            yield b'{"context": {"pad": "'
            for _ in range(20):
                yield b"x" * 8192
            yield b'"}}'

        response = client.post("/opensmith/v1/track", content=chunks(), headers=auth)
        assert response.status_code == 413

    def test_normal_body_still_works(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags", json={"context": {"targetingKey": "u"}}, headers=auth)
        assert response.status_code == 200


class TestFourthReviewPass:
    """Findings of the fourth code-review pass."""

    @pytest.mark.parametrize(
        ("stored", "served"),
        [
            ("0.85", 0.85),
            ("-0.5", -0.5),
            ("10.25", 10.25),
            ("1.10", "1.10"),
            ("01.5", "01.5"),
            (".5", ".5"),
            ("1e5", "1e5"),
            ("1.2.3", "1.2.3"),
            ("v1.5", "v1.5"),
        ],
    )
    def test_plain_decimal_strings_become_numbers_only_when_exact(self, stored: str, served: object) -> None:
        # Flagsmith keeps a decimal like 0.85 as the string "0.85" (checked on 2.295.2).
        assert typed_value(stored) == served
        assert type(typed_value(stored)) is type(served)

    def test_decimal_flag_is_a_number_in_the_answer(self, client: TestClient, auth: dict[str, str]) -> None:
        response = client.post("/ofrep/v1/evaluate/flags/price_ratio", json=BODY, headers=auth)
        assert response.json()["value"] == 0.85

    def test_events_url_in_api_form_is_accepted(self) -> None:
        settings = Settings.from_env(
            {
                "FLAGSMITH_API_URL": "http://fs:8000/api/v1/",
                "OPENSMITH_SERVER_KEYS": "ser.a",
                "OPENSMITH_EVENTS_API_URL": "http://events:8000/api/v1/",
            }
        )
        assert settings.events_api_url == "http://events:8000/api/"
