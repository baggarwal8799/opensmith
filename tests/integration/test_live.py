"""Integration tests against the running demo: real Flagsmith, real OpenSmith, four server-side shops.

Start the demo first (``./demo.sh``), then run::

    uv run pytest -m integration tests/integration

``scripts/check.sh`` and the CI workflow do both. URLs come from environment
variables, with the demo's default ports, and the keys come from ``.env.demo``.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from tests.test_contract import BULK, SINGLE, check_value_type, validator_for

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
FLAGSMITH = os.environ.get("IT_FLAGSMITH_URL", f"http://localhost:{os.environ.get('FLAGSMITH_PORT', '8000')}")
OPENSMITH = os.environ.get("IT_OPENSMITH_URL", f"http://localhost:{os.environ.get('OPENSMITH_PORT', '8080')}")
SHOPS = {
    "Node.js": os.environ.get("IT_SHOP_NODE_URL", f"http://localhost:{os.environ.get('SHOP_NODE_PORT', '3001')}"),
    "Python": os.environ.get("IT_SHOP_PYTHON_URL", f"http://localhost:{os.environ.get('SHOP_PYTHON_PORT', '3002')}"),
    "Go": os.environ.get("IT_SHOP_GO_URL", f"http://localhost:{os.environ.get('SHOP_GO_PORT', '3003')}"),
    ".NET": os.environ.get("IT_SHOP_DOTNET_URL", f"http://localhost:{os.environ.get('SHOP_DOTNET_PORT', '3005')}"),
}
FLAG_NAMES = [
    "checkout_cta",
    "discount_percent",
    "free_shipping_banner",
    "legacy_search",
    "maintenance_notice",
    "ui_config",
]


def env() -> dict[str, str]:
    path = Path(os.environ.get("IT_ENV_FILE", ROOT / ".env.demo"))
    if not path.exists():
        if os.environ.get("CI"):
            pytest.fail(f"{path} not found: ./demo.sh should have written it")
        pytest.skip(f"{path} not found: start the demo with ./demo.sh")
    values = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip()
    return values


def call(
    method: str, url: str, body: Any = None, headers: dict[str, str] | None = None
) -> tuple[int, Any, dict[str, str]]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            text, status, response_headers = response.read().decode(), response.status, dict(response.headers)
    except urllib.error.HTTPError as error:
        text, status, response_headers = error.read().decode(), error.code, dict(error.headers)
    except OSError as error:  # not running, or connection dropped
        return 0, str(error), {}
    try:
        payload = json.loads(text) if text else None
    except ValueError:
        payload = text
    return status, payload, {k.lower(): v for k, v in response_headers.items()}


def ofrep(keys: dict[str, str], path: str, context: dict[str, Any], **headers: str) -> tuple[int, Any, dict[str, str]]:
    return call(
        "POST",
        f"{OPENSMITH}{path}",
        {"context": context},
        {"Authorization": f"Bearer {keys['FLAGSMITH_CLIENT_KEY']}", **headers},
    )


def flagsmith_truth(keys: dict[str, str], user: str, country: str) -> dict[str, Any]:
    """What Flagsmith itself serves this identity, from its own identities API."""
    status, payload, _ = call(
        "POST",
        f"{FLAGSMITH}/api/v1/identities/",
        {"identifier": user, "traits": [{"trait_key": "country", "trait_value": country}]},
        {"X-Environment-Key": keys["FLAGSMITH_CLIENT_KEY"]},
    )
    assert status == 200, payload
    return {flag["feature"]["name"]: flag for flag in payload["flags"]}


def test_every_live_response_matches_the_ofrep_spec(keys: dict[str, str]) -> None:
    context = {"targetingKey": "spec-user", "country": "IN"}
    for name in FLAG_NAMES:
        status, body, _ = ofrep(keys, f"/ofrep/v1/evaluate/flags/{name}", context)
        assert status == 200, body
        validator_for(SINGLE, 200).validate(body)
        check_value_type(body)
    status, body, _ = ofrep(keys, "/ofrep/v1/evaluate/flags/not_a_flag", context)
    assert status == 404
    validator_for(SINGLE, 404).validate(body)
    status, body, _ = ofrep(keys, "/ofrep/v1/evaluate/flags", context)
    assert status == 200
    validator_for(BULK, 200).validate(body)


def test_bulk_etag_gives_304(keys: dict[str, str]) -> None:
    context = {"targetingKey": "etag-user"}
    _, _, headers = ofrep(keys, "/ofrep/v1/evaluate/flags", context)
    status, body, _ = ofrep(keys, "/ofrep/v1/evaluate/flags", context, **{"If-None-Match": headers["etag"]})
    assert status == 304
    assert body is None


def test_opensmith_agrees_with_flagsmith_for_every_user(keys: dict[str, str]) -> None:
    """For 40 identities and every flag, OpenSmith's answer is what Flagsmith's own identities API serves:
    on or off, the value (so the experiment variant too, and the segment override for India)."""
    countries = ("IN", "US", "DE")
    variants = set()
    for i in range(40):
        user, country = f"truth-{i}", countries[i % 3]
        truth = flagsmith_truth(keys, user, country)
        assert set(truth) == set(FLAG_NAMES), truth.keys()
        for name in FLAG_NAMES:
            _, body, _ = ofrep(keys, f"/ofrep/v1/evaluate/flags/{name}", {"targetingKey": user, "country": country})
            expected = truth[name]
            if not expected["enabled"]:
                assert body["reason"] == "DISABLED", (user, name, body)
                assert body.get("value") in (None, False), (user, name, body)
            elif expected["feature_state_value"] in (None, ""):
                assert body["value"] is True, (user, name, body)
            else:
                value = expected["feature_state_value"]
                if isinstance(body["value"], dict):
                    value = json.loads(value)
                assert body["value"] == value, (user, name, body, expected)
            if name == "checkout_cta":
                variants.add(body["value"])
    assert variants == {"blue", "green"}, "40 identities should land in both experiment variants"


def test_flagsmith_access_settings_apply_to_the_client_key(keys: dict[str, str], admin: dict[str, str]) -> None:
    """Settings made in Flagsmith reach OpenSmith with the environment document, and apply to apps
    that call with the public client-side key, as they would in Flagsmith's own API."""
    env_key, project = keys["FLAGSMITH_CLIENT_KEY"], keys["DEMO_PROJECT_ID"]
    server = {"Authorization": f"Bearer {keys['OPENSMITH_SERVER_KEYS'].split(',')[0]}"}
    context = {"targetingKey": "access-user", "country": "IN"}
    _, features, _ = call("GET", f"{FLAGSMITH}/api/v1/projects/{project}/features/?search=ui_config", None, admin)
    ui_config = next(f for f in features["results"] if f["name"] == "ui_config")
    feature_url = f"{FLAGSMITH}/api/v1/projects/{project}/features/{ui_config['id']}/"
    environment_url = f"{FLAGSMITH}/api/v1/environments/{env_key}/"

    def client_keys() -> list[str]:
        return [f["key"] for f in ofrep(keys, "/ofrep/v1/evaluate/flags", context)[1]["flags"]]

    def wait_for(check: Any) -> None:
        deadline = time.time() + 45
        while time.time() < deadline and not check():
            time.sleep(1)
        assert check()

    try:
        status, body, _ = call("PATCH", feature_url, {"is_server_key_only": True}, admin)
        assert status == 200, body
        status, body, _ = call(
            "PATCH", environment_url, {"allow_client_traits": False, "hide_disabled_flags": True}, admin
        )
        assert status == 200, body

        wait_for(lambda: "ui_config" not in client_keys())
        assert ofrep(keys, "/ofrep/v1/evaluate/flags/ui_config", context)[0] == 404
        server_answer = call("POST", f"{OPENSMITH}/ofrep/v1/evaluate/flags/ui_config", {"context": context}, server)
        assert server_answer[0] == 200, "the server-side key still sees server-side-only flags"

        wait_for(lambda: "legacy_search" not in client_keys())  # disabled flags hidden
        # Traits from the client are ignored, so the India segment no longer matches...
        assert ofrep(keys, "/ofrep/v1/evaluate/flags/discount_percent", context)[1]["value"] == 10
        # ...but a server app may still send them.
        server_discount = call(
            "POST", f"{OPENSMITH}/ofrep/v1/evaluate/flags/discount_percent", {"context": context}, server
        )
        assert server_discount[1]["value"] == 20
    finally:
        call("PATCH", feature_url, {"is_server_key_only": False}, admin)
        call("PATCH", environment_url, {"allow_client_traits": True, "hide_disabled_flags": False}, admin)
    wait_for(lambda: {"ui_config", "legacy_search"} <= set(client_keys()))
    assert ofrep(keys, "/ofrep/v1/evaluate/flags/discount_percent", context)[1]["value"] == 20


def test_every_language_gets_the_same_answers(keys: dict[str, str]) -> None:
    for i in range(20):
        user, country = f"parity-{i}", ("IN" if i % 2 else "DE")
        answers = {}
        for language, base in SHOPS.items():
            status, body, _ = call("GET", f"{base}/api/flags?user={user}&country={country}")
            assert status == 200, (language, body)
            answers[language] = {k: v for k, v in body.items() if k != "language"}
        first = answers["Node.js"]
        for language, answer in answers.items():
            assert answer == first, (user, language, answers)
    # The rendered pages show the same text too, not just the same JSON from /api/flags.
    rows = {}
    for language, base in SHOPS.items():
        _, page, _ = call("GET", f"{base}/?user=parity-0&country=DE")
        # Compare the text as a browser shows it (Go writes &#34; where the others write &quot;).
        rows[language] = html.unescape(re.search(r"ui_config</td><td><code>(.*?)</code>", str(page)).group(1))
    assert len(set(rows.values())) == 1, rows


def test_a_decimal_value_reads_the_same_in_every_shop(keys: dict[str, str], admin: dict[str, str]) -> None:
    """Flagsmith stores 37.5 as the string "37.5"; OpenSmith serves it as a number, every shop reads 37.5,
    and every shop shows the same price. 37.5% off $49 is $30.625, a half cent, where languages round differently."""
    env_key = keys["FLAGSMITH_CLIENT_KEY"]
    _, features, _ = call(
        "GET", f"{FLAGSMITH}/api/v1/projects/{keys['DEMO_PROJECT_ID']}/features/?search=discount_percent", None, admin
    )
    feature = next(f for f in features["results"] if f["name"] == "discount_percent")
    _, states, _ = call(
        "GET", f"{FLAGSMITH}/api/v1/environments/{env_key}/featurestates/?feature={feature['id']}", None, admin
    )
    state = next(s for s in states["results"] if s.get("feature_segment") is None and s.get("identity") is None)
    url = f"{FLAGSMITH}/api/v1/environments/{env_key}/featurestates/{state['id']}/"

    def discounts() -> dict[str, Any]:
        return {
            lang: call("GET", f"{base}/api/flags?user=decimal-user&country=DE")[1]["discountPercent"]
            for lang, base in SHOPS.items()
        }

    try:
        call("PATCH", url, {"feature_state_value": "37.5"}, admin)
        deadline = time.time() + 45
        while time.time() < deadline and set(discounts().values()) != {37.5}:
            time.sleep(1)
        assert discounts() == dict.fromkeys(SHOPS, 37.5)
        prices = {}
        for lang, base in SHOPS.items():
            _, page, _ = call("GET", f"{base}/?user=decimal-user&country=DE")
            prices[lang] = re.search(r'class="price">\$([0-9.]+)', str(page)).group(1)
        assert prices == dict.fromkeys(SHOPS, "30.63")
    finally:
        call("PATCH", url, {"feature_state_value": 10}, admin)
        deadline = time.time() + 45
        while time.time() < deadline and set(discounts().values()) != {10}:
            time.sleep(1)


def test_shops_read_the_shared_cookie_alike(keys: dict[str, str]) -> None:
    """Cookies are shared across localhost ports: every shop must decode them the same way, and survive bad ones."""
    messy = 'theme={"a":1}; foo=bar baz; shop_user=John%20Smith'
    for language, base in SHOPS.items():
        status, body, _ = call("GET", f"{base}/api/flags", headers={"Cookie": messy})
        assert status == 200, language
        assert body["user"] == "John Smith", (language, body["user"])
    # A malformed cookie (bad escape or bad UTF-8) makes every shop treat the browser as a new visitor.
    for cookie in ("shop_user=%E0", "shop_user=%zz"):
        for language, base in SHOPS.items():
            status, body, _ = call("GET", f"{base}/api/flags", headers={"Cookie": cookie})
            assert status == 200, (language, cookie)
            assert body["user"].startswith("visitor-"), (language, cookie, body["user"])


def test_a_change_in_flagsmith_reaches_every_shop(keys: dict[str, str], admin: dict[str, str]) -> None:
    env_key = keys["FLAGSMITH_CLIENT_KEY"]
    _, features, _ = call(
        "GET",
        f"{FLAGSMITH}/api/v1/projects/{keys['DEMO_PROJECT_ID']}/features/?search=free_shipping_banner",
        None,
        admin,
    )
    feature = next(f for f in features["results"] if f["name"] == "free_shipping_banner")
    _, states, _ = call(
        "GET", f"{FLAGSMITH}/api/v1/environments/{env_key}/featurestates/?feature={feature['id']}", None, admin
    )
    state = next(s for s in states["results"] if s.get("feature_segment") is None and s.get("identity") is None)

    def set_banner(enabled: bool) -> None:
        status, body, _ = call(
            "PATCH",
            f"{FLAGSMITH}/api/v1/environments/{env_key}/featurestates/{state['id']}/",
            {"enabled": enabled},
            admin,
        )
        assert status == 200, body

    def banners() -> dict[str, bool]:
        return {
            lang: call("GET", f"{base}/api/flags?user=flip-user")[1]["freeShipping"] for lang, base in SHOPS.items()
        }

    try:
        set_banner(False)
        deadline = time.time() + 45
        while time.time() < deadline and any(banners().values()):
            time.sleep(1)
        assert banners() == dict.fromkeys(SHOPS, False)
    finally:
        set_banner(True)
    deadline = time.time() + 45
    while time.time() < deadline and not all(banners().values()):
        time.sleep(1)
    assert all(banners().values())


def test_exposures_and_conversions_count_in_flagsmith_results(keys: dict[str, str], admin: dict[str, str]) -> None:
    """New shoppers through every server-side shop raise the experiment's visitors and purchases in Flagsmith.

    Every shopper's exposure is recorded by OpenSmith when the shop reads the flag;
    every fourth shopper also buys, which the shop sends to /opensmith/v1/track.

    Flagsmith recomputes results at most every 5 minutes (it answers 429 sooner),
    so this test waits for its turn when needed.
    """
    env_key, experiment = keys["FLAGSMITH_CLIENT_KEY"], keys["DEMO_EXPERIMENT_ID"]
    root = f"{FLAGSMITH}/api/v1/environments/{env_key}/experiments/{experiment}"

    def totals() -> tuple[int, int, str | None]:
        _, body, _ = call("GET", f"{root}/results/", None, admin)
        results = body.get("results") or {}  # null until Flagsmith first computes results (fresh stack)
        payload = results.get("payload") or {"metrics": [{"variants": {}}]}
        variants = payload["metrics"][0]["variants"].values()
        return sum(v["n"] for v in variants), int(sum(v["sum"] for v in variants)), results.get("as_of")

    before, bought_before, before_as_of = totals()
    run = time.time_ns()
    buyers = 0
    for i in range(60):
        base = list(SHOPS.values())[i % len(SHOPS)]
        user = f"exp-{run}-{i}"
        status, _, _ = call("GET", f"{base}/api/flags?user={user}")
        assert status == 200
        if i % 4 == 0:
            status, page, _ = call("POST", f"{base}/buy?user={user}")
            assert status == 200
            assert "Thanks!" in str(page), "the shop could not record the purchase"
            buyers += 1
    time.sleep(4)  # OpenSmith flushes events every 2 seconds

    deadline = time.time() + 400
    while True:
        call("POST", f"{root}/exposures/refresh/", {}, admin)
        status, _, _ = call("POST", f"{root}/results/refresh/", {}, admin)
        if status != 429 or time.time() > deadline:
            break
        time.sleep(15)
    assert status == 202, "Flagsmith did not accept a results refresh"

    deadline = time.time() + 60
    after, bought_after, as_of = totals()
    while (as_of == before_as_of or after < before + 60) and time.time() < deadline:
        time.sleep(2)
        after, bought_after, as_of = totals()
    assert after >= before + 60, (before, after)
    assert bought_after >= bought_before + buyers, (bought_before, bought_after, buyers)
