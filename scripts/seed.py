#!/usr/bin/env python3
"""Seed a self-hosted Flagsmith with the OpenSmith demo, and print the keys.

It uses only the Python standard library, so it runs anywhere Python 3.11+ runs.

What it creates, in project "OpenSmith Demo", environment "Production":

* ``checkout_cta``: a multivariate flag, "blue" (control) or "green" (variant),
  with a running experiment "Green checkout button" on the metric "purchase".
* ``free_shipping_banner``: a plain on/off flag, on.
* ``discount_percent``: a remote-config value, 10, and 20 for the segment
  "india" (trait ``country`` equals ``IN``).
* ``ui_config``: a JSON object, to show OFREP object flags.
* ``legacy_search``: an on/off flag, off.
* ``maintenance_notice``: a value that is switched off, so apps keep their code default.

Usage::

    python3 scripts/seed.py --url http://localhost:8000 --env-file .env.demo

It is safe to run twice: existing items are reused.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from typing import Any

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "OpenSmith-Demo-2026!"
PROJECT = "OpenSmith Demo"
ENVIRONMENT = "Production"


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token: str | None = None

    def call(self, method: str, path: str, body: Any = None, *, env_key: str | None = None) -> tuple[int, Any]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Token {self.token}"
        if env_key:
            headers["X-Environment-Key"] = env_key
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                text, status = response.read().decode(), response.status
        except urllib.error.HTTPError as error:
            text, status = error.read().decode(), error.code
        try:
            return status, json.loads(text) if text else None
        except ValueError:
            return status, text

    def ok(self, method: str, path: str, body: Any = None, **kw: Any) -> Any:
        status, payload = self.call(method, path, body, **kw)
        if status >= 400:
            raise SystemExit(f"Flagsmith {method} {path} failed with {status}: {payload}")
        return payload


def results(payload: Any) -> list[dict[str, Any]]:
    return payload["results"] if isinstance(payload, dict) and "results" in payload else payload


def wait_for(api: Api, attempts: int = 60) -> None:
    for _ in range(attempts):
        try:
            status, _ = api.call("GET", "/health/liveness/")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(2)
    raise SystemExit(f"Flagsmith is not answering at {api.base}")


def login(api: Api, email: str, password: str) -> None:
    status, payload = api.call(
        "POST",
        "/api/v1/auth/users/",
        {"email": email, "password": password, "re_password": password, "first_name": "Demo", "last_name": "Admin"},
    )
    if status == 201 and isinstance(payload, dict) and payload.get("key"):
        api.token = payload["key"]
        return
    payload = api.ok("POST", "/api/v1/auth/login/", {"email": email, "password": password})
    api.token = payload["key"]


def find(items: list[dict[str, Any]], **match: Any) -> dict[str, Any] | None:
    return next((i for i in items if all(i.get(k) == v for k, v in match.items())), None)


def seed(api: Api) -> dict[str, str]:
    # Its own organisation: a self-hosted organisation on the free plan allows one project.
    orgs = results(api.ok("GET", "/api/v1/organisations/"))
    org = find(orgs, name="OpenSmith") or api.ok("POST", "/api/v1/organisations/", {"name": "OpenSmith"})

    project = find(results(api.ok("GET", f"/api/v1/projects/?organisation={org['id']}")), name=PROJECT)
    if project is None:
        project = api.ok("POST", "/api/v1/projects/", {"name": PROJECT, "organisation": org["id"]})
    pid = project["id"]

    env = find(results(api.ok("GET", f"/api/v1/environments/?project={pid}")), name=ENVIRONMENT)
    if env is None:
        env = api.ok("POST", "/api/v1/environments/", {"name": ENVIRONMENT, "project": pid})
    env_key, env_id = env["api_key"], env["id"]

    features = {f["name"]: f for f in results(api.ok("GET", f"/api/v1/projects/{pid}/features/?page_size=100"))}

    def feature(name: str, **body: Any) -> dict[str, Any]:
        if name not in features:
            features[name] = api.ok("POST", f"/api/v1/projects/{pid}/features/", {"name": name, **body})
        return features[name]

    def env_state(feature_id: int) -> dict[str, Any]:
        states = results(api.ok("GET", f"/api/v1/environments/{env_key}/featurestates/?feature={feature_id}"))
        return next(s for s in states if s.get("feature_segment") is None and s.get("identity") is None)

    def set_state(feature_id: int, enabled: bool, value: Any = None) -> None:
        state = env_state(feature_id)
        body: dict[str, Any] = {"enabled": enabled}
        if value is not None:
            body["feature_state_value"] = value
        api.ok("PATCH", f"/api/v1/environments/{env_key}/featurestates/{state['id']}/", body)

    banner = feature("free_shipping_banner", default_enabled=True, description="Show the free-shipping banner")
    set_state(banner["id"], True)
    legacy = feature("legacy_search", default_enabled=False, description="Old search page, switched off")
    set_state(legacy["id"], False)
    discount = feature(
        "discount_percent",
        default_enabled=True,
        initial_value="10",
        description="Discount shown at checkout, in percent",
    )
    set_state(discount["id"], True, 10)
    ui = feature(
        "ui_config",
        default_enabled=True,
        initial_value=json.dumps({"accent": "#2563eb", "showReviews": True, "maxItems": 12}),
        description="UI settings as a JSON object",
    )
    set_state(ui["id"], True)
    notice = feature(
        "maintenance_notice",
        default_enabled=False,
        initial_value="Checkout is down for maintenance",
        description="A message with a value but switched off: apps keep their code default",
    )
    set_state(notice["id"], False)

    # Segment "india": country == IN gets a 20% discount.
    segments = results(api.ok("GET", f"/api/v1/projects/{pid}/segments/"))
    india = find(segments, name="india") or api.ok(
        "POST",
        f"/api/v1/projects/{pid}/segments/",
        {
            "name": "india",
            "project": pid,
            "rules": [
                {
                    "type": "ALL",
                    "rules": [
                        {"type": "ANY", "conditions": [{"property": "country", "operator": "EQUAL", "value": "IN"}]}
                    ],
                    "conditions": [],
                }
            ],
        },
    )
    feature_segments = results(
        api.ok("GET", f"/api/v1/features/feature-segments/?environment={env_id}&feature={discount['id']}")
    )
    fseg = find(feature_segments, segment=india["id"]) or api.ok(
        "POST",
        "/api/v1/features/feature-segments/",
        {"feature": discount["id"], "segment": india["id"], "environment": env_id},
    )
    states = results(api.ok("GET", f"/api/v1/environments/{env_key}/featurestates/?feature={discount['id']}"))
    if not any(st.get("feature_segment") == fseg["id"] for st in states):
        status, payload = api.call(
            "POST",
            "/api/v1/features/featurestates/",
            {
                "enabled": True,
                "feature_state_value": {"type": "int", "integer_value": 20},
                "feature": discount["id"],
                "environment": env_id,
                "feature_segment": fseg["id"],
            },
        )
        if status >= 400 and "already exists" not in str(payload):
            raise SystemExit(f"Could not create the india override: {status} {payload}")

    # Multivariate flag + experiment.
    cta = feature(
        "checkout_cta",
        type="MULTIVARIATE",
        initial_value="blue",
        description="Colour of the checkout button (A/B test)",
        multivariate_options=[{"type": "unicode", "string_value": "green", "default_percentage_allocation": 0}],
    )
    options = results(api.ok("GET", f"/api/v1/projects/{pid}/features/{cta['id']}/mv-options/"))
    green = options[0]
    if green.get("key") != "green":
        api.ok(
            "PATCH",
            f"/api/v1/projects/{pid}/features/{cta['id']}/mv-options/{green['id']}/",
            {
                "key": "green",
                "type": "unicode",
                "string_value": "green",
                "default_percentage_allocation": green.get("default_percentage_allocation", 0),
                "feature": cta["id"],
            },
        )

    warehouses = results(api.ok("GET", f"/api/v1/environments/{env_key}/warehouse-connections/"))
    if not warehouses:
        api.ok(
            "POST",
            f"/api/v1/environments/{env_key}/warehouse-connections/",
            {"warehouse_type": "postgres", "name": "Flagsmith database", "config": {"source": "flagsmith_database"}},
        )

    metrics = results(api.ok("GET", f"/api/v1/environments/{env_key}/experiment-metrics/"))
    metric = find(metrics, name="purchase") or api.ok(
        "POST",
        f"/api/v1/environments/{env_key}/experiment-metrics/",
        {
            "name": "purchase",
            "aggregation": "occurrence",
            "direction": "up",
            "description": "Visitor bought something",
            "definition": {"version": 1, "event": "purchase"},
        },
    )

    experiments = results(api.ok("GET", f"/api/v1/environments/{env_key}/experiments/"))
    experiment = next(
        (e for e in experiments if e["name"] == "Green checkout button" and e["status"] in ("created", "running")), None
    )
    if experiment is None:
        experiment = api.ok(
            "POST",
            f"/api/v1/environments/{env_key}/experiments/",
            {
                "feature": cta["id"],
                "name": "Green checkout button",
                "hypothesis": "A green checkout button gets more purchases than the blue one",
                "metrics": [{"metric": metric["id"], "expected_direction": "increase"}],
                "experiment_rollout": {
                    "enabled": True,
                    "rollout_percentage": 100,
                    "feature_state_value": {"type": "string", "value": "blue"},
                    "multivariate_feature_state_values": [
                        {"multivariate_feature_option": green["id"], "percentage_allocation": 50}
                    ],
                },
            },
        )
    if experiment["status"] == "created":
        api.ok("POST", f"/api/v1/environments/{env_key}/experiments/{experiment['id']}/start/", {})

    keys = results(api.ok("GET", f"/api/v1/environments/{env_key}/api-keys/"))
    server = find(keys, name="opensmith", active=True) or api.ok(
        "POST", f"/api/v1/environments/{env_key}/api-keys/", {"name": "opensmith"}
    )

    return {
        "FLAGSMITH_CLIENT_KEY": env_key,
        "OPENSMITH_SERVER_KEYS": server["key"],
        "DEMO_PROJECT_ID": str(pid),
        "DEMO_EXPERIMENT_ID": str(experiment["id"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--url", default=f"http://localhost:{os.environ.get('FLAGSMITH_PORT', '8000')}", help="Flagsmith base URL"
    )
    parser.add_argument("--env-file", default=".env.demo", help="Where to write the keys")
    parser.add_argument("--email", default=ADMIN_EMAIL, help="Flagsmith admin email (created if new)")
    parser.add_argument("--password", default=ADMIN_PASSWORD, help="Flagsmith admin password")
    args = parser.parse_args()

    api = Api(args.url)
    wait_for(api)
    login(api, args.email, args.password)
    values = seed(api)
    values["FLAGSMITH_ADMIN_EMAIL"] = args.email
    values["FLAGSMITH_ADMIN_PASSWORD"] = args.password
    with open(args.env_file, "w", encoding="utf-8") as handle:
        handle.write("# Written by scripts/seed.py for the local demo. Local-only credentials.\n")
        for name, value in values.items():
            handle.write(f"{name}={value}\n")
    print(json.dumps({k: v for k, v in values.items() if "PASSWORD" not in k}, indent=2))
    print(f"Saved to {args.env_file}", file=sys.stderr)


if __name__ == "__main__":
    main()
