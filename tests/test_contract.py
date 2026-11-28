"""OpenSmith's responses checked against the official OFREP OpenAPI spec.

Every status code the spec gives a body schema for is validated against it: 200, 400
and 404 for one flag; 200 and 400 for bulk; 500 for both. 304 has no body, as the
spec says. The spec defines 401 and 403 with no body; OpenSmith adds a JSON
``errorDetails`` there. Two responses are outside the spec: 413 (request body over
64 KB) and 503 with ``Retry-After`` (environment not loaded yet).

The spec file (tests/spec/ofrep-openapi.yaml) is a copy of
https://github.com/open-feature/protocol/blob/main/service/openapi.yaml,
Apache-2.0. Each response body is validated against the schema the spec gives
for that endpoint and status code.

One adjustment: in ``evaluationSuccess`` the spec puts the value types in a
``oneOf``, but ``codeDefaultFlag`` (an object with no required properties)
matches every response, and an integer matches both ``integerFlag`` and
``floatFlag``. Under a strict ``oneOf`` no valid response can pass. The tests
read that one union as ``anyOf`` and add their own stricter check,
``check_value_type``, that every value is exactly one OFREP type or absent.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
from referencing import Registry as SchemaRegistry
from referencing import Resource
from referencing.jsonschema import DRAFT202012

from opensmith.app import create_app
from opensmith.sources import Registry
from tests.conftest import SPEC, FakeSource, demo_flags

SPEC_URI = "urn:ofrep-openapi"


@lru_cache(maxsize=1)
def spec() -> dict[str, Any]:
    with SPEC.open(encoding="utf-8") as handle:
        document: dict[str, Any] = yaml.safe_load(handle)
    value_union = document["components"]["schemas"]["evaluationSuccess"]["allOf"][1]
    value_union["anyOf"] = value_union.pop("oneOf")
    return document


def check_value_type(flag: dict[str, Any]) -> None:
    """Stricter than the spec: the value is a boolean, string, number or object, or absent."""
    if "value" in flag:
        assert isinstance(flag["value"], (bool, str, int, float, dict)), flag
    else:
        assert flag["reason"] == "DISABLED", flag


def validator_for(path: str, status: int) -> Draft202012Validator:
    document = spec()
    response = document["paths"][path]["post"]["responses"][str(status)]
    schema = response["content"]["application/json"]["schema"]
    resource = Resource.from_contents(document, default_specification=DRAFT202012)
    registry: SchemaRegistry = SchemaRegistry().with_resource(SPEC_URI, resource)
    ref = schema["$ref"].replace("#", f"{SPEC_URI}#", 1)
    return Draft202012Validator({"$ref": ref}, registry=registry)


SINGLE = "/ofrep/v1/evaluate/flags/{key}"
BULK = "/ofrep/v1/evaluate/flags"
BODY = {"context": {"targetingKey": "user-1", "country": "IN"}}


@pytest.mark.parametrize("key", sorted(demo_flags()))
def test_single_success_matches_spec(client: TestClient, auth: dict[str, str], key: str) -> None:
    response = client.post(f"/ofrep/v1/evaluate/flags/{key}", json=BODY, headers=auth)
    assert response.status_code == 200
    validator_for(SINGLE, 200).validate(response.json())
    check_value_type(response.json())


def test_flag_not_found_matches_spec(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post("/ofrep/v1/evaluate/flags/nope", json=BODY, headers=auth)
    validator_for(SINGLE, 404).validate(response.json())


@pytest.mark.parametrize("content", [b"{bad", b'{"context": 1}', b'{"context": {"targetingKey": 2}}'])
def test_single_400_matches_spec(client: TestClient, auth: dict[str, str], content: bytes) -> None:
    response = client.post("/ofrep/v1/evaluate/flags/x", content=content, headers=auth)
    assert response.status_code == 400
    validator_for(SINGLE, 400).validate(response.json())


def test_bulk_success_matches_spec(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post(BULK, json=BODY, headers=auth)
    validator_for(BULK, 200).validate(response.json())
    for flag in response.json()["flags"]:
        check_value_type(flag)


def test_bulk_400_matches_spec(client: TestClient, auth: dict[str, str]) -> None:
    response = client.post(BULK, content=b"[]", headers=auth)
    assert response.status_code == 400
    validator_for(BULK, 400).validate(response.json())


def test_validator_really_rejects_bad_bodies() -> None:
    """Guard against a validator that accepts anything."""
    errors = list(validator_for(SINGLE, 200).iter_errors({"key": "x", "reason": "NOT_A_REASON", "value": True}))
    assert errors


class Exploding(FakeSource):
    """An environment whose evaluation fails unexpectedly."""

    def get_flag(self, subject: Any, name: str) -> Any:
        raise RuntimeError("boom")

    def all_flags(self, subject: Any) -> Any:
        raise RuntimeError("boom")


@pytest.mark.parametrize(("path", "url"), [(SINGLE, "/ofrep/v1/evaluate/flags/x"), (BULK, BULK)])
def test_500_matches_spec(path: str, url: str, auth: dict[str, str]) -> None:
    client = TestClient(create_app(Registry([Exploding(flags=demo_flags())])), raise_server_exceptions=False)
    response = client.post(url, json=BODY, headers=auth)
    assert response.status_code == 500
    validator_for(path, 500).validate(response.json())


@pytest.mark.parametrize("path", [SINGLE, BULK])
def test_auth_failures_use_the_status_codes_the_spec_defines(client: TestClient, path: str) -> None:
    """The spec defines 401 and 403 with no body schema; OpenSmith adds a JSON ``errorDetails``."""
    url = path.replace("{key}", "x")
    responses = spec()["paths"][path]["post"]["responses"]
    missing = client.post(url, json=BODY)
    wrong = client.post(url, json=BODY, headers={"Authorization": "Bearer wrong"})
    assert (missing.status_code, wrong.status_code) == (401, 403)
    assert {"401", "403"} <= responses.keys()
    assert "content" not in responses["401"] and "content" not in responses["403"]
    assert isinstance(missing.json()["errorDetails"], str) and isinstance(wrong.json()["errorDetails"], str)


def test_304_has_no_body_as_the_spec_says(client: TestClient, auth: dict[str, str]) -> None:
    etag = client.post(BULK, json=BODY, headers=auth).headers["etag"]
    response = client.post(BULK, json=BODY, headers={**auth, "If-None-Match": etag})
    assert response.status_code == 304
    assert response.content == b""
    assert "304" in spec()["paths"][BULK]["post"]["responses"]
