# OpenSmith

**Only 7 of Flagsmith's SDKs send A/B test events on their own. OpenSmith lets apps in other languages (.NET, Ruby, iOS and more) read self-hosted Flagsmith flags and join its experiments, with no Flagsmith SDK.**

It does it through OpenFeature, the CNCF standard for feature flags. OpenFeature has a standard web API for flags, OFREP, with a ready-made provider for many languages. Flagsmith's open-source API has no OFREP endpoint yet ([#3617](https://github.com/Flagsmith/flagsmith/issues/3617)); OpenSmith is one. It runs next to self-hosted Flagsmith, answers with Flagsmith's own flag engine, and records each visitor's experiment exposure in Flagsmith Experimentation.

Built for **Toggle Wars: The Flagsmith Experimentation Hackathon** by team **Smithworkers**, entered in **[Track 03](#track-03-at-a-glance)** (Build on Open Source Flagsmith) and **[Track 01](#track-01-at-a-glance)** (Test Something Real).

![A flag switched off in self-hosted Flagsmith reaches the .NET shop and the browser shop, neither of which has a Flagsmith SDK](docs/demo.gif)

*A flag switched off in the Flagsmith dashboard reaches a .NET shop and a browser shop within seconds; neither has a Flagsmith SDK. The demo video (under 3 minutes) is [docs/demo.mp4](docs/demo.mp4).*

![Apps use the OpenFeature SDK and an OFREP provider; OpenSmith evaluates flags with Flagsmith's own engine, applies Flagsmith's access rules and records experiment exposures; self-hosted Flagsmith holds the flags and the experiment results](docs/architecture.svg)

## Track 03 at a glance

| What the track looks for | In OpenSmith |
|---|---|
| Self-hosted Flagsmith | Open-source Flagsmith 2.295.2 (API, task processor, Postgres) in Docker Compose, seeded through Flagsmith's API. One command: `./demo.sh` |
| An integration | OpenFeature's standard protocol in front of self-hosted Flagsmith, proven with five shops: Node.js, Python, Go, .NET and the browser, each using only its language's OpenFeature OFREP provider |
| A developer tool | One container, two settings. API docs at `/docs` you can try from the browser, `traffic.py` (simulated shoppers, checked against the known truth), `calibrate.py` (many seeded experiments) and `check.sh` |
| Easy for others to reuse | `docker build` and `docker run` with a Flagsmith URL and a server-side key ([how](#use-it-with-your-own-flagsmith)); MIT licence; [MANUAL_TEST.md](MANUAL_TEST.md) walks through every feature; CI boots the whole demo |

## Track 01 at a glance

| What the track looks for | In OpenSmith ([details](#the-ab-test-green-vs-blue-checkout-button)) |
|---|---|
| A clear hypothesis | A green checkout button gets more purchases than the blue one. Deliberately simple: what is really under test is whether experiments measured through OpenSmith come out right |
| Versions behind a flag | `checkout_cta`: control = blue, green = green, split 50/50 by Flagsmith Experimentation |
| A metric from real events | `purchase`, joined by identity to the `$flag_exposure` OpenSmith sends when it serves a variant |
| Results you can explain | The shoppers are simulated with a known +100% lift, so the result can be checked. Flagsmith measured +100.0% and counted exactly the 2,000 visitors and 324 purchases sent. In 40 more experiments the truth was inside the interval 39 times and the counts were exact every time ([every run](#every-run)) |

## Why

- **Only some apps can join a Flagsmith A/B test.** Experiment events are sent by Flagsmith's JS, React, Python, Java, Node, Go and Flutter SDKs ([docs](https://docs.flagsmith.com/experimentation/run-an-experiment)). With the others, .NET for example, an app reads flags but would have to call Flagsmith's events API itself to take part. OpenSmith records the exposure on the server, at the moment it serves a variant.
- **Flagsmith's open-source API has no OFREP endpoint yet.** The request has been open since March 2024 ([#3617](https://github.com/Flagsmith/flagsmith/issues/3617)). Flagsmith's [OpenFeature providers](https://docs.flagsmith.com/clients/openfeature) each sit on a Flagsmith SDK, so apps using OpenFeature's generic OFREP providers can't reach Flagsmith. Flagsmith's own plan for native OFREP ([#8434](https://github.com/Flagsmith/flagsmith/issues/8434)) was closed as "not planned" on GitHub on 26 Nov 2026 and moved to their internal tracker. OpenSmith works today and stays close to that plan ([comparison](docs/REFERENCE.md#compared-with-flagsmiths-planned-native-ofrep)).
- **One service instead of one SDK per language.** An app already on OpenFeature switches to self-hosted Flagsmith by pointing its OFREP provider at OpenSmith (a URL and a key); conversions for experiments take one extra call to `/opensmith/v1/track`, because OpenFeature's `track()` has no OFREP endpoint yet.

## How Flagsmith is used

- **Self-hosted Flagsmith** is the source of truth for every flag, segment and experiment. The demo seeds it through its Admin API: six flags (on/off, number, text, JSON, multivariate), a segment with an override, a metric and an experiment.
- **Flagsmith's own flag engine** makes every decision: OpenSmith runs the official Flagsmith Python SDK in local evaluation mode, so segments, percentage splits and variants work exactly as in Flagsmith, in memory.
- **Flagsmith's access settings** apply to apps that use the public client-side key, as in Flagsmith's own API: server-side-only flags, "Hide disabled flags from SDKs", "Persist traits when using client-side SDK keys" and "Hide sensitive data". Segment, reason and experiment names are never sent to the public key.
- **Flagsmith Experimentation** gets a `$flag_exposure` event for each visitor served a variant (once per visitor every 5 minutes per OpenSmith process, not on every poll) and a `purchase` event for each conversion, through Flagsmith's events API. Its dashboard computes the result.
- **Flagsmith's flag analytics** get usage counts for single-flag evaluations.

## Quick start

You need Docker with Compose v2 and Python 3.11+. The first run downloads Flagsmith and builds five small shops, which takes several minutes depending on your connection; later runs take about a minute.

```bash
./demo.sh
```

It starts self-hosted Flagsmith, seeds it, and builds OpenSmith and the same small shop written five times: **Node.js**, **Python**, **Go** and **.NET** on the server, and one **in the browser**. None of them has a Flagsmith SDK. The browser shop polls OpenSmith with ETag/304, so it updates itself when a flag changes.

| What | URL |
|---|---|
| Flagsmith dashboard | http://localhost:8000 (log in with `admin@example.com` / `OpenSmith-Demo-2026!`) |
| OpenSmith API docs | http://localhost:8080/docs (click **Authorize**, paste the client key from `.env.demo`, then **Try it out**) |
| Shops in Node.js, Python, Go, .NET | http://localhost:3001, :3002, :3003, :3005 (add `/?user=alice&country=IN`) |
| Shop in the browser | http://localhost:3004/?user=alice&country=IN |

Then:

```bash
# Ask OpenSmith directly, the way any OFREP provider does
curl -s -X POST http://localhost:8080/ofrep/v1/evaluate/flags/checkout_cta \
  -H "Authorization: Bearer $(grep FLAGSMITH_CLIENT_KEY .env.demo | cut -d= -f2)" \
  -d '{"context":{"targetingKey":"alice","country":"IN"}}'

# 2,000 simulated shoppers through the four server shops, then Flagsmith's A/B result
python3 scripts/traffic.py
```

In the Flagsmith dashboard, switch `free_shipping_banner` off: every shop drops the banner within seconds, the browser one without a reload. To check every feature by hand, follow [MANUAL_TEST.md](MANUAL_TEST.md). Stop with `./demo.sh down`, or `./demo.sh reset` to delete the data too.

## The A/B test: green vs blue checkout button

**Hypothesis:** a green checkout button gets more purchases than the blue one. It is deliberately simple. The shoppers are simulated (the hackathon allows it) with a known truth: green shoppers buy 20% of the time, blue 10%, a true lift of +100%. So the real question this experiment answers is the one that matters for OpenSmith: **are experiments run through OpenSmith, from apps with no Flagsmith SDK, measured correctly?**

| | |
|---|---|
| **Versions behind a flag** | The multivariate flag `checkout_cta`: `control` = `"blue"`, `green` = `"green"`, split 50/50 in the Flagsmith experiment "Green checkout button". Flagsmith assigns each visitor by a hash of their identity (and the environment), so a visitor keeps the same button in every shop and on every visit. |
| **Metric, from real events** | `purchase`, should increase. OpenSmith sends a `$flag_exposure` event when it serves a visitor their variant; each shop sends a `purchase` event through `/opensmith/v1/track` when the visitor buys. Flagsmith joins them by identity. The traffic goes through the Node.js, Python, Go and .NET shops. |
| **Pass criteria** (decided before the measured runs; this repository has no earlier history to prove that) | 1. Flagsmith counts exactly the visitors and purchases the shops sent, in every run. 2. The true lift is inside Flagsmith's 95% credible interval in about 95% of runs. 3. With no real difference (A/A), Flagsmith calls green the winner (chance to beat control above 95%) in about 5% of runs. For anyone re-running `calibrate.py`, a numeric rule (written after our runs): fail if any count differs, if fewer than 17 of 20 planted runs cover the truth, or if more than 3 of 20 A/A runs call green the winner. |
| **Sample size** | 2,000 shoppers per run (about 1,000 per group): over 99% power for 10% against 20%. It suits only large effects; the details are in [docs/RUNS.md](docs/RUNS.md#sample-size). |

### The headline run

On a fresh demo (`./demo.sh reset && ./demo.sh`), `python3 scripts/traffic.py --seed 1`:

```
The experiment in Flagsmith: 'Green checkout button' (running)
  hypothesis  A green checkout button gets more purchases than the blue one
  flag        checkout_cta, 100% of visitors enrolled: control = blue 50%, green = green 50%
  metric      purchase, should increase, from $flag_exposure and purchase events

What the shops saw (sent through OpenSmith):
  shop      variant  visitors  bought
  Node.js   control       256      30
  Node.js   green         244      51
  Python    control       245      25
  Python    green         255      56
  Go        control       238      25
  Go        green         262      50
  .NET      control       247      26
  .NET      green         253      61

What Flagsmith Experimentation reports for 'Green checkout button':
  control    986 visitors   106 purchases  (10.8%)
  green     1014 visitors   218 purchases  (21.5%)
  green: lift +100% (95% credible interval +57% to +143%), chance to beat control over 99.9%

The simulated shoppers buy 20% of the time on green and 10% on blue: a true lift of +100%.
Flagsmith measured +100%; the true value is inside its 95% credible interval.

Flagsmith counted exactly the 2000 visitors and 324 purchases this run sent.
```

The same run in Flagsmith's dashboard:

![Flagsmith Experimentation after the headline run: 2,000 users enrolled, green beats control by +100.0%, 95% credible interval 57.0% to 143.0%, over 99% chance to be best](docs/experiment-results.png)

For this run, criteria 1 and 2 pass: the counts are exact and the true lift is inside the interval. The split, 986 and 1,014, is close to 50/50 (chi-square p = 0.53). The +100.0% is close to the truth partly by luck; the next runs show the spread.

### Every run

One run proves little, so the design was repeated. Each run below used 2,000 shoppers; the planted runs used green 20% and blue 10%, the A/A runs 10% and 10%.

**Seeded runs, each on a fresh demo** (`traffic.py --seed N`):

| Run | True lift | Flagsmith's lift | 95% credible interval | Chance green beats control | Truth inside | Counts exact |
|---|---|---|---|---|---|---|
| seed 1 (headline) | +100% | +100% | +57% to +143% | over 99.9% | yes | yes (2,000 / 324) |
| seed 2 | +100% | +89% | +50% to +128% | over 99.9% | yes | yes (2,000 / 335) |
| seed 3 | +100% | +72% | +32% to +111% | over 99.9% | yes | yes (2,000 / 279) |
| seed 4 | +100% | +119% | +69% to +169% | over 99.9% | yes | yes (2,000 / 294) |
| seed 5 | +100% | +112% | +65% to +159% | over 99.9% | yes | yes (2,000 / 309) |
| A/A seed 1 | 0% | -8% | -31% to +16% | 26.2% | yes | yes (2,000 / 219) |
| A/A seed 2 | 0% | +0% | -24% to +24% | 49.6% | yes | yes (2,000 / 230) |
| A/A seed 3 | 0% | +3% | -25% to +31% | 58.5% | yes | yes (2,000 / 186) |

**40 more runs, each a new Flagsmith experiment** (`calibrate.py`, seeds 1001–1020 planted and 2001–2020 A/A):

| | 20 planted runs (true lift +100%) | 20 A/A runs (true lift 0%) |
|---|---|---|
| Lift Flagsmith measured: average (range) | +105% (+74% to +138%) | +2% (−36% to +34%) |
| True lift inside the 95% credible interval | **20 of 20** (95% CI 84% to 100%) | **19 of 20** (76% to 99%) |
| Green called the winner (chance to beat control above 95%) | 20 of 20 | **1 of 20** (1% to 24%), about 5% expected |
| Control favoured (chance to beat control below 5%) | 0 of 20 | 4 of 20 |
| Flagsmith counted exactly what was sent | **20 of 20** | **20 of 20** |

All three criteria pass (20 of 20, 19 of 20, and 1 of 20). In the A/A runs the chance to beat control also fell below 5% four times, so 5 of 20 crossed 95% one way or the other, where about 2 are expected. Since the counts were exact, that spread is in the simulated purchases themselves, not in the measurement; with 20 runs it is within what chance allows. The split check (chi-square) for the seeded runs gives p from 0.05 to 0.93; seed 3 (956 and 1,044) is the lowest, about what 8 runs make likely. [docs/RUNS.md](docs/RUNS.md) has the raw output of every measured run, the sample-size reasoning, and a summary of the runs made while building, before the design was fixed (lifts between +42% and +114%, one of whose intervals missed the truth).


## Use it with your own Flagsmith

```bash
docker build -t opensmith .
docker run -p 8080:8080 \
  -e FLAGSMITH_API_URL=https://flagsmith.example.com/api/v1/ \
  -e OPENSMITH_SERVER_KEYS=ser.xxxxxxxx \
  opensmith
```

Create the server-side key in Flagsmith under **Environment settings > Keys**. In your app, point the OFREP provider at OpenSmith with the environment's **client-side** key, for example in .NET:

```csharp
await Api.Instance.SetProviderAsync(new OfrepProvider(new OfrepOptions("http://localhost:8080")
{
    Headers = new Dictionary<string, string> { ["Authorization"] = $"Bearer {flagsmithClientKey}" },
}));
var color = await Api.Instance.GetClient().GetStringValueAsync("checkout_cta", "blue",
    EvaluationContext.Builder().SetTargetingKey(userId).Build());
```

Record a conversion with one call:

```bash
curl -X POST http://localhost:8080/opensmith/v1/track -H "Authorization: Bearer $FLAGSMITH_CLIENT_KEY" \
  -d '{"event": "purchase", "targetingKey": "alice", "value": 49}'
```

[docs/REFERENCE.md](docs/REFERENCE.md) has the code for Node.js, Python, Go and the browser, every setting, how each Flagsmith flag maps to an OFREP answer, and how OpenSmith behaves under failure.

## Proof: tests and checks

```bash
./scripts/check.sh           # everything, including the live demo (Docker)
./scripts/check.sh --quick   # no Docker
```

- **210 unit and contract test cases** (pytest, counting parametrised cases), 99% line and branch coverage, strict mypy. They cover the mapping rules, the HTTP API, Flagsmith's access settings, exposure de-duplication, input limits, and evaluation through the real Flagsmith SDK on an environment document exported from Flagsmith 2.295.2. Responses are validated against the official OFREP `openapi.yaml` for every status the spec gives a body (200, 400, 404, 500), plus 304, 401 and 403.
- **14 integration tests** against the live demo: answers match Flagsmith's own identities API for 40 identities and all 6 flags (on or off and the value, which for the experiment flag is the variant); Flagsmith's access settings, switched in Flagsmith, apply to the client key and not the server key; the Node.js, Python, Go, .NET and browser shops agree for every user; a flag change reaches every shop; a decimal reads the same everywhere; new shoppers' exposures and purchases reach Flagsmith's results.
- **CI** (`.github/workflows/ci.yml`), on pushes to `main` and on pull requests: the quick checks, a Go build, a .NET build, and a job that boots the whole demo in GitHub Actions, runs the integration tests (with headless Chromium) and then `calibrate.py --check`, which fails the build unless Flagsmith counts exactly what was sent.

## Limits and next steps

- **Where it belongs.** OpenSmith is a separate service until Flagsmith ships native OFREP. The same routes would fit Flagsmith's [Edge Proxy](https://github.com/Flagsmith/edge-proxy), which is also a Python local-evaluation service.
- **Local evaluation stores nothing in Flagsmith.** Identities and traits seen by OpenSmith don't appear under Identities, and segments on traits stored in Flagsmith (not sent in the request) won't match. Identity overrides apply only if Flagsmith includes them in the environment document; the tests don't cover them.
- **One process, in memory.** Exposure de-duplication lives in the process, so several replicas each send their own (Flagsmith still counts each identity once). The SDK buffers up to 1,000 events between flushes. `/track` is open to anyone with the public key, like Flagsmith's own client SDKs; put a rate limit in front of it in production.
- **No published image yet**: build it from the repository (`docker build`).
- **Typed values are guessed from Flagsmith's text**, so a flag holding `"2.5"` arrives as a number; see the reference for how to keep such flags as text.
- **No server-sent events yet**, so clients poll, which is cheap with ETag/304. Conversions need the small `/opensmith/v1/track` extension until OFREP adds tracking.

## Project layout

```
src/opensmith/   app.py (HTTP API), mapping.py (rules), sources.py (Flagsmith SDK), config.py, __main__.py
demo/            the same shop in Node.js, Python, Go, .NET and the browser, plus a shared page template
scripts/         seed.py (demo data), traffic.py (simulated shoppers), calibrate.py (seeded experiments), check.sh
tests/           unit, contract (tests/spec = the official OFREP spec) and integration tests
docs/            REFERENCE.md, CODE_GUIDE.md (how the code works), architecture diagram, demo video and GIF,
                 experiment results screenshot
```

## Credits

- [Flagsmith](https://github.com/Flagsmith/flagsmith): its open-source core, Python SDK and flag engine.
- [OpenFeature](https://openfeature.dev): the OFREP specification and the providers used in the demo.

MIT licensed. The bundled OFREP spec copy is Apache-2.0.
