"""The browser shop, in a real headless Chromium: OpenFeature web SDK + OFREP web provider.

Needs Playwright (``uv run --with playwright==1.65.2 python -m playwright install chromium``);
skipped when it is not installed. scripts/check.sh and CI install it.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

import pytest

from tests.integration.test_live import FLAGSMITH, OPENSMITH, SHOPS, call

pytestmark = pytest.mark.integration

WEB = os.environ.get("IT_SHOP_WEB_URL", f"http://localhost:{os.environ.get('SHOP_WEB_PORT', '3004')}")


def browser_flags(page: Any) -> dict[str, Any]:
    page.wait_for_function("document.body.dataset.ready === 'true'", timeout=30000)
    return json.loads(page.evaluate("document.body.dataset.flags"))


@pytest.fixture(scope="module")
def page() -> Any:
    if os.environ.get("CI"):
        import playwright.sync_api as playwright_api  # in CI a missing Playwright must fail, never skip
    else:
        playwright_api = pytest.importorskip("playwright.sync_api")
    with playwright_api.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        yield browser.new_page()
        browser.close()


def test_browser_gets_the_same_flags_as_the_server_shops(keys: dict[str, str], page: Any) -> None:
    for user, country in (("web-alice", "IN"), ("web-bob", "DE"), ("web-carol", "US")):
        page.goto(f"{WEB}/?user={user}&country={country}")
        in_browser = browser_flags(page)
        _, node, _ = call("GET", f"{SHOPS['Node.js']}/api/flags?user={user}&country={country}")
        for name in ("checkoutCta", "variant", "freeShipping", "discountPercent", "ui", "notice"):
            assert in_browser[name] == node[name], (user, name, in_browser, node)


def test_browser_follows_a_change_in_flagsmith(keys: dict[str, str], admin: dict[str, str], page: Any) -> None:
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
    url = f"{FLAGSMITH}/api/v1/environments/{env_key}/featurestates/{state['id']}/"

    page.goto(f"{WEB}/?user=web-flip&country=IN")
    assert browser_flags(page)["freeShipping"] is True
    try:
        call("PATCH", url, {"enabled": False}, admin)
        # No reload: the web provider polls OpenSmith (ETag/304) and the page re-renders itself.
        deadline = time.time() + 45
        while time.time() < deadline and browser_flags(page)["freeShipping"]:
            page.wait_for_timeout(1000)
        assert browser_flags(page)["freeShipping"] is False
        assert page.locator(".banner").count() == 0
    finally:
        call("PATCH", url, {"enabled": True}, admin)
        # Wait until OpenSmith serves the restored value, so later tests see a settled state.
        deadline = time.time() + 45
        while time.time() < deadline:
            _, body, _ = call(
                "POST",
                f"{OPENSMITH}/ofrep/v1/evaluate/flags/free_shipping_banner",
                {"context": {"targetingKey": "web-flip"}},
                {"Authorization": f"Bearer {env_key}"},
            )
            if body and body.get("value") is True:
                break
            time.sleep(1)


def test_browser_purchase_is_recorded(keys: dict[str, str], page: Any) -> None:
    page.goto(f"{WEB}/?user=web-buyer-{time.time_ns()}&country=IN")
    browser_flags(page)
    page.locator("button").first.click()
    page.wait_for_selector(".msg", timeout=10000)
    assert page.locator(".msg").inner_text().startswith("Thanks!")


@pytest.mark.parametrize("failure", ["503", "unreachable"])
def test_browser_recovers_when_opensmith_is_not_available_at_first(
    keys: dict[str, str], page: Any, failure: str
) -> None:
    """OpenSmith refuses the first bulk requests (503 while loading, or no connection at all).
    The page must still render, with code defaults, and fill in the real values once OpenSmith answers.

    A fresh browser profile is used: the OFREP web provider caches flags in localStorage, and a
    cached visitor would (rightly) have real values at once."""
    refused = {"count": 0}

    def refuse_twice(route: Any) -> None:
        if refused["count"] < 2:
            refused["count"] += 1
            if failure == "503":
                route.fulfill(status=503, headers={"Access-Control-Allow-Origin": "*"}, body='{"errorDetails": "x"}')
            else:
                route.abort("connectionrefused")
        else:
            route.continue_()

    context = page.context.browser.new_context()
    fresh = context.new_page()
    try:
        fresh.route("**/ofrep/v1/evaluate/flags*", refuse_twice)
        fresh.goto(f"{WEB}/?user=web-retry-{failure}-{time.time_ns()}&country=IN")
        fresh.wait_for_function("document.body.dataset.flags !== undefined", timeout=10000)
        first = json.loads(fresh.evaluate("document.body.dataset.flags"))
        assert first["discountPercent"] == 0  # the code default: the page rendered, not stuck on "Loading"
        deadline = time.time() + 40
        while time.time() < deadline:
            if json.loads(fresh.evaluate("document.body.dataset.flags"))["discountPercent"] == 20:
                break
            fresh.wait_for_timeout(1000)
        assert json.loads(fresh.evaluate("document.body.dataset.flags"))["discountPercent"] == 20
        assert refused["count"] == 2
    finally:
        context.close()
