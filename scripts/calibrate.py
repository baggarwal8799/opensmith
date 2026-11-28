#!/usr/bin/env python3
"""Check that experiments measured through OpenSmith come out right, over many seeded runs.

Each run is a new Flagsmith experiment on the demo's ``checkout_cta`` flag (the previous
one is ended first), so runs never share data. For every run the script sends seeded
simulated shoppers through the shops with ``traffic.py``'s code, asks Flagsmith for the
result, and records:

* whether Flagsmith counted exactly the visitors and purchases the shops sent;
* whether the true lift (set by the buy rates) is inside Flagsmith's 95% credible interval;
* whether Flagsmith calls green the winner (chance to beat control above 95%); with no real
  difference (an A/A test) that should happen in about 5% of runs.

Run it on a fresh demo (``./demo.sh reset && ./demo.sh``), for example:

    python3 scripts/calibrate.py --runs 20 --green-rate 0.2 --blue-rate 0.1   # planted +100% lift
    python3 scripts/calibrate.py --runs 20 --green-rate 0.1 --blue-rate 0.1   # A/A: no real difference

It prints one line per run and a summary with 95% (Wilson) intervals for the rates.
Uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import traffic  # the shoppers and the Flagsmith calls are the same as in traffic.py


def wilson(k: int, n: int) -> tuple[float, float]:
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return 0.0, 1.0
    z, p = 1.96, k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def experiment_template(base: str, env: dict[str, str], auth: dict[str, str]) -> dict[str, Any]:
    """The demo experiment's flag, hypothesis and metric, with an even split over the flag's variants.

    The rollout is rebuilt from the flag itself, because a completed experiment no longer has one.
    """
    _, demo = traffic.request("GET", f"{traffic.experiment_url(base, env)}/", None, auth)
    feature = demo["feature"]
    options = feature["multivariate_options"]
    share = 100 / (len(options) + 1)
    return {
        "name": demo["name"],
        "feature": feature,
        "hypothesis": demo["hypothesis"],
        "metrics": demo["metrics"],
        "experiment_rollout": {
            "rollout_percentage": 100,
            "feature_state_value": {"type": "string", "value": feature["initial_value"]},
            "multivariate_feature_state_values": [
                {"multivariate_feature_option": option["id"], "percentage_allocation": share} for option in options
            ],
        },
    }


def new_experiment(base: str, env: dict[str, str], auth: dict[str, str], template: dict[str, Any], label: str) -> int:
    """End the running experiment on the flag and start a fresh one with the same set-up."""
    root = f"{base}/api/v1/environments/{env['FLAGSMITH_CLIENT_KEY']}/experiments/"
    status, current = traffic.request("GET", root, None, auth)
    items = current.get("results", current) if isinstance(current, dict) else current or []
    for item in items:
        if item.get("status") == "running" and item["feature"]["id"] == template["feature"]["id"]:
            # Completing with "control" ends the experiment and leaves the flag on its control value.
            status, body = traffic.request(
                "POST", f"{root}{item['id']}/complete/", {"rollout_decision": "control"}, auth
            )
            if status not in (200, 202, 204):
                raise SystemExit(f"Could not end experiment {item['id']} ({status}): {body}")
    rollout = template["experiment_rollout"]
    body = {
        "feature": template["feature"]["id"],
        "name": label if label == template["name"] else f"Calibration {label}",
        "hypothesis": template["hypothesis"],
        "metrics": [
            {"metric": m["metric"], "expected_direction": m["expected_direction"]} for m in template["metrics"]
        ],
        "experiment_rollout": {
            "enabled": True,
            "rollout_percentage": rollout["rollout_percentage"],
            "feature_state_value": rollout["feature_state_value"],
            "multivariate_feature_state_values": rollout["multivariate_feature_state_values"],
        },
    }
    status, created = traffic.request("POST", root, body, auth)
    if status not in (200, 201) or not isinstance(created, dict):
        raise SystemExit(f"Could not create an experiment ({status}): {created}")
    status, started = traffic.request("POST", f"{root}{created['id']}/start/", {}, auth)
    if status not in (200, 202, 204):
        raise SystemExit(f"Could not start experiment {created['id']} ({status}): {started}")
    return int(created["id"])


def wait_for_opensmith(seconds: float) -> None:
    """Give OpenSmith time to download the environment document with the new experiment.

    A fixed wait, not a probe: asking OpenSmith for the flag with a test identity would record
    that identity's exposure, and it would then be counted in the experiment. The demo refreshes
    the document every 5 seconds; set --pickup above OPENSMITH_REFRESH_SECONDS elsewhere.
    """
    time.sleep(seconds)


def result(base: str, env: dict[str, str], auth: dict[str, str], experiment_id: int) -> dict[str, Any]:
    root = f"{base}/api/v1/environments/{env['FLAGSMITH_CLIENT_KEY']}/experiments/{experiment_id}"
    time.sleep(15)  # OpenSmith flushes every 2 s, and Flagsmith ingests events asynchronously
    traffic.request("POST", f"{root}/exposures/refresh/", {}, auth)
    traffic.request("POST", f"{root}/results/refresh/", {}, auth)
    deadline = time.time() + 180
    while time.time() < deadline:
        _, body = traffic.request("GET", f"{root}/results/", None, auth)
        payload = ((body.get("results") if isinstance(body, dict) else None) or {}).get("payload")
        if payload and (payload["metrics"][0].get("inference") or {}).get("green"):
            return dict(payload["metrics"][0])
        time.sleep(3)
    raise SystemExit(f"Flagsmith gave no estimate for experiment {experiment_id} within 3 minutes (too few visitors?)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--first-seed", type=int, default=101)
    parser.add_argument("--visitors", type=int, default=2000)
    parser.add_argument("--green-rate", type=float, default=0.20)
    parser.add_argument("--blue-rate", type=float, default=0.10)
    parser.add_argument("--env-file", default=".env.demo")
    parser.add_argument("--flagsmith", default=f"http://localhost:{os.environ.get('FLAGSMITH_PORT', '8000')}")
    parser.add_argument(
        "--pickup", type=float, default=12, help="seconds to wait for OpenSmith to see a new experiment"
    )
    parser.add_argument("--check", action="store_true", help="exit 1 unless Flagsmith counted exactly what was sent")
    args = parser.parse_args()

    env = traffic.load_env(args.env_file)
    auth = traffic.flagsmith_login(args.flagsmith, env)
    if not auth:
        raise SystemExit(f"Could not log in to Flagsmith; run ./demo.sh first ({args.env_file})")
    template = experiment_template(args.flagsmith, env, auth)
    ports = {
        k: os.environ.get(f"SHOP_{k.upper()}_PORT", v)
        for k, v in {"node": "3001", "python": "3002", "go": "3003", "dotnet": "3005"}.items()
    }
    shops = {
        "Node.js": f"http://localhost:{ports['node']}",
        "Python": f"http://localhost:{ports['python']}",
        "Go": f"http://localhost:{ports['go']}",
        ".NET": f"http://localhost:{ports['dotnet']}",
    }
    rates = {"green": args.green_rate, "control": args.blue_rate}
    true_lift = 100 * (args.green_rate / args.blue_rate - 1)
    rows = []
    print(
        f"{args.runs} runs of {args.visitors} shoppers;"
        f" green buys {100 * args.green_rate:g}%, blue {100 * args.blue_rate:g}%"
        f" (true lift {traffic.pct(true_lift)})"
    )
    print(
        f"{'seed':>5} {'lift':>6} {'95% interval':>18} {'beats control':>14} {'truth inside':>13} {'counts exact':>13}"
    )
    for seed in range(args.first_seed, args.first_seed + args.runs):
        experiment_id = new_experiment(args.flagsmith, env, auth, template, f"seed {seed}")
        wait_for_opensmith(args.pickup)
        random.seed(seed)
        sent = traffic.simulate(shops, args.visitors, rates, f"cal{seed}")
        metric = result(args.flagsmith, env, auth, experiment_id)
        inf = metric["inference"]["green"]
        lift, low, high, win = (100 * inf[k] for k in ("lift", "ci_low", "ci_high", "chance_to_win"))
        mine = {}
        for shop in sent["seen"]:
            for variant, n in sent["seen"][shop].items():
                seen, bought = mine.get(variant, (0, 0))
                mine[variant] = (seen + n, bought + sent["bought"][shop].get(variant, 0))
        theirs = {v: (s["n"], int(s["sum"])) for v, s in metric["variants"].items()}
        exact = mine == theirs
        inside = low <= true_lift <= high
        rows.append({"inside": inside, "exact": exact, "winner": win > 95})
        print(
            f"{seed:>5} {traffic.pct(lift):>6} {traffic.pct(low) + ' to ' + traffic.pct(high):>18} {win:>13.1f}%"
            f" {'yes' if inside else 'NO':>13} {'yes' if exact else 'NO':>13}",
            flush=True,
        )
        print(f"       sent (visitors, purchases) {sorted(mine.items())}; Flagsmith counted {sorted(theirs.items())}")
    n = len(rows)
    for label, key in (
        ("true lift inside the 95% interval", "inside"),
        ("Flagsmith counted exactly what was sent", "exact"),
        ("green called the winner (chance to beat control > 95%)", "winner"),
    ):
        k = sum(r[key] for r in rows)
        lo, hi = wilson(k, n)
        print(f"{label}: {k} of {n} ({100 * k / n:.0f}%, 95% interval {100 * lo:.0f}% to {100 * hi:.0f}%)")
    # Leave the demo as it was: a fresh, running experiment with the demo's name, recorded in the env file.
    demo_id = new_experiment(args.flagsmith, env, auth, template, template["name"])
    path = Path(args.env_file)
    lines = [
        f"DEMO_EXPERIMENT_ID={demo_id}" if line.startswith("DEMO_EXPERIMENT_ID=") else line
        for line in path.read_text().splitlines()
    ]
    path.write_text("\n".join(lines) + "\n")
    print(f"The demo's experiment '{template['name']}' is running again (id {demo_id}, in {args.env_file}).")
    if args.check and not all(r["exact"] for r in rows):
        raise SystemExit("Flagsmith's counts differ from what the shops sent")


if __name__ == "__main__":
    main()
