#!/usr/bin/env python3
"""Send simulated shoppers through the demo's server-side shops, then show the A/B result.

Each simulated shopper:

1. opens one of the shops (Node.js, Python, Go or .NET, in turn) with a new user id.
   The shop asks OpenSmith for its flags, and OpenSmith records an experiment
   exposure in Flagsmith for that user's variant of ``checkout_cta``;
2. buys with a set probability for its variant (by default 20% on green and 10% on
   blue; give both the same rate for an A/A test, which should show no clear winner).
   The shop sends the purchase to OpenSmith's /track, and OpenSmith passes it
   to Flagsmith as the experiment's ``purchase`` metric.

At the end the script asks Flagsmith to recompute the experiment and prints the
result Flagsmith reports: visitors and conversions per variant, the lift with its
95% credible interval, and the chance that green beats control. It then checks the
result against what it knows: whether the true lift is inside the interval, and
whether Flagsmith counted exactly the visitors and purchases this run sent (true
on a fresh demo). Uses only the Python standard library.

    python3 scripts/traffic.py                                   # 2,000 shoppers
    python3 scripts/traffic.py --visitors 2000 --seed 1          # repeatable on a fresh demo
    python3 scripts/traffic.py --green-rate 0.1 --blue-rate 0.1  # A/A test
"""

from __future__ import annotations

import argparse
import calendar
import json
import os
import random
import secrets
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from typing import Any

COUNTRIES = ["IN", "US", "DE", "GB", "BR", "IN", "JP", "IN"]


def load_env(path: str) -> dict[str, str]:
    values: dict[str, str] = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    name, value = line.split("=", 1)
                    values[name] = value
    return values


def request(method: str, url: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})}
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            text, status = response.read().decode(), response.status
    except urllib.error.HTTPError as error:
        text, status = error.read().decode(), error.code
    except OSError as error:  # connection refused or dropped: report it instead of crashing
        return 0, str(error)
    try:
        return status, json.loads(text) if text else None
    except ValueError:
        return status, text


def simulate(shops: dict[str, str], visitors: int, rates: dict[str, float], run_id: str) -> dict[str, Any]:
    seen: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    bought: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    names = list(shops)
    for i in range(visitors):
        language = names[i % len(names)]
        base = shops[language]
        user, country = f"sim-{run_id}-{i}", random.choice(COUNTRIES)
        status, flags = request("GET", f"{base}/api/flags?user={user}&country={country}")
        if status != 200:
            raise SystemExit(f"{language} shop at {base} answered {status}: {flags}")
        variant = flags.get("variant") or "control"
        seen[language][variant] += 1
        if random.random() < rates.get(variant, rates["control"]):
            buy_status, page = request("POST", f"{base}/buy?user={user}&country={country}")
            # The shops answer 200 either way; only "Thanks!" means OpenSmith accepted the purchase.
            if buy_status == 200 and "Thanks!" in str(page):
                bought[language][variant] += 1
        progress(i + 1, visitors)
    return {"seen": seen, "bought": bought}


def progress(done: int, total: int) -> None:
    """A live progress bar on a terminal; one line per 100 shoppers otherwise (logs, CI)."""
    if sys.stderr.isatty():
        if done % 10 == 0 or done == total:
            bar = "█" * (30 * done // total)
            print(
                f"\r  {done:>5} / {total} shoppers  {bar:<30}",
                end="\n" if done == total else "",
                file=sys.stderr,
                flush=True,
            )
    elif done % 100 == 0 or done == total:
        print(f"  {done} / {total} shoppers done", file=sys.stderr, flush=True)


def print_local(summary: dict[str, Any]) -> None:
    print("\nWhat the shops saw (sent through OpenSmith):")
    print(f"  {'shop':<9} {'variant':<8} {'visitors':>8} {'bought':>7}")
    for language in summary["seen"]:
        for variant in sorted(summary["seen"][language]):
            print(
                f"  {language:<9} {variant:<8} {summary['seen'][language][variant]:>8}"
                f" {summary['bought'][language].get(variant, 0):>7}"
            )


def flagsmith_login(base: str, env: dict[str, str]) -> dict[str, str] | None:
    status, login = request(
        "POST",
        f"{base}/api/v1/auth/login/",
        {"email": env["FLAGSMITH_ADMIN_EMAIL"], "password": env["FLAGSMITH_ADMIN_PASSWORD"]},
    )
    if status != 200 or not isinstance(login, dict):
        print(f"Could not log in to Flagsmith ({status}); skipping what Flagsmith reports.")
        return None
    return {"Authorization": f"Token {login['key']}"}


def experiment_url(base: str, env: dict[str, str]) -> str:
    return f"{base}/api/v1/environments/{env['FLAGSMITH_CLIENT_KEY']}/experiments/{env['DEMO_EXPERIMENT_ID']}"


def print_experiment(base: str, env: dict[str, str], auth: dict[str, str]) -> None:
    """Print the experiment as Flagsmith defines it: hypothesis, variants and split, metric."""
    status, experiment = request("GET", f"{experiment_url(base, env)}/", None, auth)
    if status != 200 or not isinstance(experiment, dict):
        print(f"Could not read the experiment from Flagsmith ({status}).")
        return
    feature, rollout = experiment["feature"], experiment["experiment_rollout"]
    shares = {
        item["multivariate_feature_option"]: item["percentage_allocation"]
        for item in rollout.get("multivariate_feature_state_values", [])
    }
    variants = [
        f"{option['key']} = {option['string_value']} {shares.get(option['id'], 0):g}%"
        for option in feature["multivariate_options"]
    ]
    control = f"control = {rollout['feature_state_value']['value']} {100 - sum(shares.values()):g}%"
    metric = experiment["metrics"][0]
    print(f"The experiment in Flagsmith: '{experiment['name']}' ({experiment['status']})")
    print(f"  hypothesis  {experiment['hypothesis']}")
    print(
        f"  flag        {feature['name']}, {rollout['rollout_percentage']:g}% of visitors enrolled:"
        f" {', '.join([control, *variants])}"
    )
    print(
        f"  metric      {metric['metric_name']}, should {metric['expected_direction']},"
        " from $flag_exposure and purchase events"
    )


def flagsmith_result(
    base: str,
    env: dict[str, str],
    auth: dict[str, str],
    wait_seconds: int,
    rates: dict[str, float],
    sent: dict[str, Any],
) -> None:
    root = experiment_url(base, env)

    time.sleep(12)  # OpenSmith flushes every 2 s, and Flagsmith ingests events asynchronously
    request("POST", f"{root}/exposures/refresh/", {}, auth)
    request("POST", f"{root}/results/refresh/", {}, auth)
    asked = time.time()
    payload = None
    fresh = False
    for _ in range(max(1, wait_seconds // 3)):
        _, result = request("GET", f"{root}/results/", None, auth)
        # Anything but a JSON object (connection error, HTML error page) means "no result yet".
        results = (result.get("results") if isinstance(result, dict) else None) or {}
        payload = results.get("payload")
        as_of = results.get("as_of")
        fresh = bool(as_of) and calendar.timegm(time.strptime(as_of[:19], "%Y-%m-%dT%H:%M:%S")) >= asked - 5
        if payload and fresh:
            break
        time.sleep(3)
    if not payload:
        print("Flagsmith has no result yet. Try again in a few minutes (it refreshes at most every 5 minutes).")
        return

    metric = payload["metrics"][0]
    if fresh:
        print("\nWhat Flagsmith Experimentation reports for 'Green checkout button':")
    else:
        print("\nFlagsmith's latest result for 'Green checkout button' was computed BEFORE these shoppers")
        print("(Flagsmith recomputes results at most every 5 minutes; run this again later to include them):")
    counted = metric.get("variants", {})
    for variant, stats in sorted(counted.items()):
        rate = 100 * stats["sum"] / stats["n"] if stats["n"] else 0
        print(f"  {variant:<8} {stats['n']:>5} visitors  {int(stats['sum']):>4} purchases  ({rate:.1f}%)")
    for variant, inference in (metric.get("inference") or {}).items():
        if inference:
            lift, win = 100 * inference["lift"], 100 * inference["chance_to_win"]
            chance = "over 99.9%" if win > 99.9 else "under 0.1%" if win < 0.1 else f"{win:.1f}%"
            interval = ""
            if inference.get("ci_low") is not None and inference.get("ci_high") is not None:
                low, high = 100 * inference["ci_low"], 100 * inference["ci_high"]
                interval = f" (95% credible interval {pct(low)} to {pct(high)})"
            print(f"  {variant}: lift {pct(lift)}{interval}, chance to beat control {chance}")
            if fresh and variant == "green" and interval and rates.get("control"):
                true_lift = 100 * (rates["green"] / rates["control"] - 1)
                inside = "inside" if low <= true_lift <= high else "outside"
                print(
                    f"\nThe simulated shoppers buy {100 * rates['green']:g}% of the time on green and"
                    f" {100 * rates['control']:g}% on blue: a true lift of {pct(true_lift)}."
                    f"\nFlagsmith measured {pct(lift)}; the true value is {inside} its 95% credible interval."
                )
    if fresh:
        print_count_check(counted, sent)
    if fresh and not metric.get("inference"):
        print("  (Not enough data yet for a winner; Flagsmith refreshes results at most every 5 minutes.)")


def pct(value: float) -> str:
    """A whole percentage with its sign, never "-0%"."""
    return f"{round(value):+d}%"


def print_count_check(counted: dict[str, Any], sent: dict[str, Any]) -> None:
    """Compare what Flagsmith counted with what the shops sent in this run."""
    mine = {
        variant: (
            sum(sent["seen"][shop].get(variant, 0) for shop in sent["seen"]),
            sum(sent["bought"][shop].get(variant, 0) for shop in sent["bought"]),
        )
        for variant in {v for shop in sent["seen"] for v in sent["seen"][shop]}
    }
    theirs = {variant: (stats["n"], int(stats["sum"])) for variant, stats in counted.items()}
    if theirs == mine:
        visitors, purchases = sum(n for n, _ in mine.values()), sum(b for _, b in mine.values())
        print(f"\nFlagsmith counted exactly the {visitors} visitors and {purchases} purchases this run sent.")
    else:
        print(
            "\nFlagsmith's totals differ from this run's: it counts every visitor since the experiment"
            " started, so earlier runs, tests and clicks are included. Run ./demo.sh reset first for a clean run."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--visitors", type=int, default=2000, help="shoppers to send (2,000 detects 10%% vs 20%% reliably)"
    )
    parser.add_argument("--green-rate", type=float, default=0.20, help="purchase probability with the green button")
    parser.add_argument("--blue-rate", type=float, default=0.10, help="purchase probability with the blue button")
    parser.add_argument("--env-file", default=".env.demo")
    parser.add_argument("--flagsmith", default=f"http://localhost:{os.environ.get('FLAGSMITH_PORT', '8000')}")
    parser.add_argument("--node", default=f"http://localhost:{os.environ.get('SHOP_NODE_PORT', '3001')}")
    parser.add_argument("--python", default=f"http://localhost:{os.environ.get('SHOP_PYTHON_PORT', '3002')}")
    parser.add_argument("--go", default=f"http://localhost:{os.environ.get('SHOP_GO_PORT', '3003')}")
    parser.add_argument("--dotnet", default=f"http://localhost:{os.environ.get('SHOP_DOTNET_PORT', '3005')}")
    parser.add_argument("--wait", type=int, default=60, help="seconds to wait for Flagsmith to recompute results")
    parser.add_argument("--seed", type=int, default=None, help="random seed, for a repeatable run")
    args = parser.parse_args()

    sys.stdout.reconfigure(line_buffering=True)  # keep stdout and the stderr progress lines in order
    random.seed(args.seed)
    env = load_env(args.env_file)
    shops = {"Node.js": args.node, "Python": args.python, "Go": args.go, ".NET": args.dotnet}
    auth = None
    needed = {"FLAGSMITH_CLIENT_KEY", "DEMO_EXPERIMENT_ID", "FLAGSMITH_ADMIN_EMAIL", "FLAGSMITH_ADMIN_PASSWORD"}
    if needed <= env.keys():
        auth = flagsmith_login(args.flagsmith, env)
    else:
        print(f"{args.env_file} not found: run ./demo.sh first to see what Flagsmith reports.")
    if auth:
        print_experiment(args.flagsmith, env, auth)
    # With --seed, the shoppers' ids are fixed too, so a run on a fresh demo is repeatable.
    run_id = f"seed{args.seed}" if args.seed is not None else secrets.token_hex(3)
    print(f"Sending {args.visitors} simulated shoppers (run {run_id}) through {', '.join(shops)}...", file=sys.stderr)
    rates = {"green": args.green_rate, "control": args.blue_rate}
    summary = simulate(shops, args.visitors, rates, run_id)
    print_local(summary)
    if auth:
        flagsmith_result(args.flagsmith, env, auth, args.wait, rates, summary)


if __name__ == "__main__":
    main()
