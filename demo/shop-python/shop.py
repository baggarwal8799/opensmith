"""OpenSmith demo shop, Python edition.

This app has no Flagsmith SDK. It reads every flag through the OpenFeature
Python SDK and the official OFREP provider, pointed at OpenSmith.

    GET  /?user=<id>&country=<cc>   the shop page
    GET  /api/flags?user=&country=  the evaluated flags as JSON (used by the traffic script)
    POST /buy?user=<id>             records a "purchase" conversion through OpenSmith
    GET  /health                    liveness
"""

from __future__ import annotations

import html
import http.client
import json
import math
import os
import re
import secrets
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from openfeature import api
from openfeature.contrib.provider.ofrep import OFREPProvider
from openfeature.evaluation_context import EvaluationContext

OPENSMITH_URL = os.environ.get("OPENSMITH_URL", "http://localhost:8080")
CLIENT_KEY = os.environ.get("FLAGSMITH_CLIENT_KEY", "")
PORT = int(os.environ.get("PORT", "3002"))
LANGUAGE = "Python"
TEMPLATE = Path(os.environ.get("PAGE_TEMPLATE", Path(__file__).parent.parent / "shared" / "page.html")).read_text()

# Point OpenFeature at OpenSmith. The Flagsmith client-side key goes in the standard Bearer header.
api.set_provider(OFREPProvider(base_url=OPENSMITH_URL, headers_factory=lambda: {"Authorization": f"Bearer {CLIENT_KEY}"}))
flags = api.get_client("shop-python")


def read_number(key: str, default: int, context: EvaluationContext) -> int | float:
    """A number flag, whole or decimal, read the way the Node.js and browser shops read it.

    The Python OFREP provider type-checks strictly: get_integer_value rejects 12.5 and
    get_float_value rejects 20. Whole numbers are the common case, so ask for an integer
    first (one evaluation) and only ask again, as a float, for a decimal.
    """
    details = flags.get_integer_details(key, default, context)
    if details.error_code is None:
        return details.value
    value = flags.get_float_value(key, float(default), context)
    return int(value) if value.is_integer() else value


def read_flags(user: str, country: str) -> dict[str, Any]:
    """Read every flag the shop uses. Each call is a standard OpenFeature call with a code default."""
    context = EvaluationContext(targeting_key=user, attributes={"country": country})
    cta = flags.get_string_details("checkout_cta", "blue", context)
    return {
        "checkoutCta": cta.value,
        "variant": cta.variant,
        "inExperiment": bool((cta.flag_metadata or {}).get("inExperiment")),
        "freeShipping": flags.get_boolean_value("free_shipping_banner", False, context),
        "discountPercent": read_number("discount_percent", 0, context),
        "ui": flags.get_object_value("ui_config", {"accent": "#111827", "showReviews": False, "maxItems": 4}, context),
        "notice": flags.get_string_value("maintenance_notice", "", context),
        "legacySearch": flags.get_boolean_value("legacy_search", False, context),
    }


def track_purchase(user: str, amount: float) -> bool:
    """OFREP has no tracking endpoint, so conversions go to OpenSmith's small /track extension."""
    request = urllib.request.Request(
        f"{OPENSMITH_URL}/opensmith/v1/track",
        data=json.dumps({"event": "purchase", "targetingKey": user, "value": amount}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {CLIENT_KEY}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status == 202
    except (urllib.error.URLError, OSError, http.client.HTTPException):  # refused or restarting: "Not recorded"
        return False


def safe_color(value: Any) -> str:
    """The accent goes inside a <style> block, where HTML escaping does not help: accept only a hex colour."""
    return value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{3,8}", value) else "#111827"


def decode_cookie(raw: str) -> str:
    """Decode the shared cookie like the other shops do; anything malformed means a new visitor."""
    if re.search(r"%(?![0-9A-Fa-f]{2})", raw):
        return ""
    try:
        return unquote(raw, errors="strict")
    except UnicodeDecodeError:
        return ""


def page(user: str, country: str, f: dict[str, Any], message: str = "") -> str:
    price = 49.0
    # Whole cents, half-cent rounded up, the same formula in every shop.
    off = min(100.0, max(0.0, f["discountPercent"]))  # a discount outside 0-100% from remote config is clamped
    cents = math.floor(price * 100 * (100 - off) / 100 + 0.5)
    final = f"{cents // 100}.{cents % 100:02d}"
    shown = str(f["discountPercent"])  # shortest exact form, like JavaScript String() and Go %g
    e = html.escape
    values = {
        "LANGUAGE": LANGUAGE,
        "ACCENT": safe_color(f["ui"].get("accent")),
        "BUTTON": "#16a34a" if f["checkoutCta"] == "green" else "#2563eb",
        "BANNER": '<div class="banner">Free shipping on every order today</div>' if f["freeShipping"] else "",
        "NOTICE": f'<div class="notice">{e(f["notice"])}</div>' if f["notice"] else "",
        "PRICE": f"${final}",
        "WAS": f'<span class="was">${price:.2f}</span>' if f["discountPercent"] else "",
        "DISCOUNT_LINE": f"<div>{shown}% off for you</div>" if f["discountPercent"] else "",
        "BUY_ACTION": f"/buy?user={quote(user)}&country={quote(country)}",
        "MESSAGE": f'<div class="msg">{e(message)}</div>' if message else "",
        "USER": e(user),
        "COUNTRY": e(country or "-"),
        "CTA": e(f["checkoutCta"]),
        "VARIANT": e(f["variant"] or "-"),
        "IN_EXPERIMENT": ", in experiment" if f["inExperiment"] else "",
        "FREE_SHIPPING": "true" if f["freeShipping"] else "false",
        "DISCOUNT": shown,
        "UI": f"accent {safe_color(f['ui'].get('accent'))}",  # only the field the shop uses
        "NOTICE_VALUE": e(f["notice"] or "(code default: empty)"),
    }
    return re.sub(r"{{([A-Z_]+)}}", lambda m: values.get(m.group(1), ""), TEMPLATE)


class Shop(BaseHTTPRequestHandler):
    def _visitor(self) -> tuple[str, str]:
        query = parse_qs(urlparse(self.path).query)
        # A regex, not SimpleCookie: SimpleCookie stops at the first cookie it can't parse, and other
        # apps on localhost share this cookie header.
        match = re.search(r"(?:^|;\s*)shop_user=([^;]+)", self.headers.get("Cookie", ""))
        user = (query.get("user") or [""])[0] or (decode_cookie(match.group(1)) if match else "")
        return user or f"visitor-{secrets.token_hex(4)}", (query.get("country") or [""])[0]

    def _send(self, status: int, body: str, content_type: str, user: str | None = None) -> None:
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if user:
            self.send_header("Set-Cookie", f"shop_user={quote(user)}; Path=/; SameSite=Lax")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/health":
            self._send(200, json.dumps({"status": "ok", "language": LANGUAGE}), "application/json")
            return
        user, country = self._visitor()
        if path == "/api/flags":
            self._send(200, json.dumps({"language": LANGUAGE, "user": user, **read_flags(user, country)}),
                       "application/json")
        elif path == "/":
            self._send(200, page(user, country, read_flags(user, country)), "text/html; charset=utf-8", user)
        else:
            self._send(404, "Not found", "text/plain")

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/buy":
            self._send(404, "Not found", "text/plain")
            return
        user, country = self._visitor()
        message = "Thanks! Your purchase was recorded for the experiment." if track_purchase(user, 49) else "Not recorded"
        self._send(200, page(user, country, read_flags(user, country), message), "text/html; charset=utf-8", user)

    def log_message(self, format: str, *args: Any) -> None:  # quieter logs
        return


if __name__ == "__main__":
    print(f"shop-python on :{PORT}, flags from {OPENSMITH_URL}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Shop).serve_forever()
