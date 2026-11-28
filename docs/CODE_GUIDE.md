# How OpenSmith works

A guide for reviewers and contributors: the ideas behind the project, then every file, the tests and the demo. Read it in order the first time. Every section ends with the files to open next to it.

**Contents**

1. The ideas you need first
2. The big picture
3. One request, step by step
4. The files, one by one
5. Experiments: exposures and conversions
6. The tests, and what each one proves
7. The demo: seed, shops, traffic
8. Running everything
9. Design questions and answers
10. Try it yourself
11. Glossary

---

## 1. The ideas you need first

### 1.1 Feature flags

A feature flag is a switch that lives outside the code. The code asks "is `free_shipping_banner` on?" and shows the banner only if it is. You can flip it in a dashboard without deploying.

Flags can also carry a **value** ("remote config"), for example `discount_percent = 10`, or a JSON object like `{"accent": "#2563eb"}`.

### 1.2 Flagsmith

Flagsmith is an open-source feature flag platform. The parts that matter here:

- **Project > Environment.** An environment (say "Production") has its own flag values. Each environment has two kinds of key:
  - **Client-side key** (a random string like `aBcD1234eFgH...`): public. Apps use it to read flags. It is safe in a browser.
  - **Server-side key** (`ser.xxx`): secret. It can download the **environment document**.
- **Environment document.** One JSON file with *everything* needed to evaluate flags: every flag, every segment rule, every override. An SDK in "local evaluation" mode downloads it and then decides flags in memory, with no network call per decision.
- **Identity and traits.** An identity is a user, identified by a string (the *identifier*). Traits are facts about them, for example `country = IN`.
- **Segment.** A rule over traits, such as "country equals IN". A segment can override a flag's value. The demo's `india` segment gives a 20% discount instead of 10%.
- **Multivariate flag.** A flag with several values (variants) and a percentage split. In the demo, `checkout_cta` is "blue" (the **control**) or "green" (a variant with key `green`), 50/50. The split is decided by hashing the identity, so the same user always gets the same variant ("sticky").
- **Flag engine.** The code that turns (environment document + identity + traits) into flag values. Flagsmith publishes it as a Python package, `flagsmith-flag-engine`.

### 1.3 Flagsmith Experimentation (A/B tests)

An **experiment** runs on a multivariate flag:

1. You state a **hypothesis**, for example "green gets more purchases than blue".
2. You choose a **metric**, for example the `purchase` event, with aggregation "occurrence": did the user buy at least once?
3. Flagsmith splits users between control and variant.
4. Two kinds of **events** are sent to Flagsmith:
   - **Exposure** (`$flag_exposure`): "user X was shown variant Y". It says who is in which group.
   - **Conversion** (`purchase`): "user X bought". It says who succeeded.
5. Flagsmith joins the two by identifier and computes, for each variant:
   - visitors (`n`) and conversions (`sum`);
   - **lift**, how much better than control;
   - **chance to win**, the Bayesian probability that the variant really is better.

Without exposures, Flagsmith cannot know who saw which version, so the experiment has no data. Only some Flagsmith SDKs send exposures: JS, React, Python, Java, Node, Go and Flutter. The others, .NET included, read flags but do not send experiment events.

### 1.4 OpenFeature

OpenFeature is a vendor-neutral standard for reading flags, run by the CNCF. An app writes:

```js
client.getBooleanValue("free_shipping_banner", false, { targetingKey: "alice" })
```

Underneath sits a **provider**, a plug-in for one flag system. Changing the provider changes the flag system, and the app code stays the same. Key words:

- **Evaluation context:** who the flag is for. `targetingKey` is the user id, and other fields (for example `country`) are attributes.
- **Code default:** the second argument (`false` above). The app uses it when the flag cannot be read.
- **Details:** besides the value, an evaluation returns a `reason` (why this value), a `variant`, `flagMetadata` and maybe an `errorCode`.

### 1.5 OFREP

OFREP is OpenFeature's **standard web API** for flags. If a flag system answers these HTTP calls, the official "OFREP provider" in any language can use it:

- `POST /ofrep/v1/evaluate/flags/{key}` with body `{"context": {...}}` evaluates **one** flag. Server apps use it.
- `POST /ofrep/v1/evaluate/flags` evaluates **all** flags at once. Browser and mobile apps use it: they fetch everything, keep it, and poll for changes.
- Success looks like `{"key", "value", "reason", "variant", "metadata"}`.
- Errors look like `{"key", "errorCode", "errorDetails"}`, with codes such as `FLAG_NOT_FOUND`, `INVALID_CONTEXT` and `PARSE_ERROR`.
- Bulk responses carry an **ETag**, a fingerprint of the answer. When the client sends it back in `If-None-Match` and nothing changed, the server answers `304 Not Modified` with no body. That makes polling cheap.

**Flagsmith does not speak OFREP. OpenSmith makes it speak OFREP.** That is the whole project in one sentence.

---

## 2. The big picture

```mermaid
flowchart LR
  subgraph Apps["Apps: no Flagsmith SDK"]
    N[Node.js shop<br/>OpenFeature + OFREP provider]
    P[Python shop<br/>OpenFeature + OFREP provider]
    G[Go shop<br/>OpenFeature + OFREP provider]
    D[.NET shop<br/>OpenFeature + OFREP provider]
  end
  subgraph OS[OpenSmith]
    A[app.py<br/>HTTP API]
    M[mapping.py<br/>rules]
    S[sources.py<br/>Flagsmith SDK, local evaluation]
  end
  F[(Self-hosted Flagsmith)]
  N & P & G & D -- "POST /ofrep/v1/evaluate/..." --> A
  N & P & G & D -- "POST /opensmith/v1/track" --> A
  A --> M
  A --> S
  S -- "GET environment-document (every few seconds)" --> F
  S -- "POST /api/v1/events ($flag_exposure, purchase)" --> F
  S -- "POST analytics/flags (usage counts)" --> F
```

Three layers, each in its own file:

| Layer | File | Knows about |
|---|---|---|
| HTTP | `app.py` | URLs, headers, status codes, JSON bodies |
| Rules | `mapping.py` | How a Flagsmith flag becomes an OFREP answer. Pure functions, no network |
| Flagsmith | `sources.py` | The Flagsmith SDK, environment documents, events |

This split is deliberate. The rules are the part most likely to be questioned ("why is a disabled flag DISABLED?"), so they sit in one place with no network code, where they are easy to test.

**The most important design decision:** OpenSmith does **not** re-implement Flagsmith's targeting. It runs the official Flagsmith Python SDK in local evaluation mode, so every decision is made by Flagsmith's own engine. That is why its answers match Flagsmith's for every user, as the integration test `test_opensmith_agrees_with_flagsmith_for_every_user` proves.

---

## 3. One request, step by step

The Go shop asks for `checkout_cta` for user `alice` in India.

```mermaid
sequenceDiagram
  participant Shop as Go shop
  participant Prov as OFREP provider (Go)
  participant App as OpenSmith app.py
  participant Map as mapping.py
  participant Src as sources.py (Flagsmith SDK)
  participant FS as Flagsmith
  Shop->>Prov: StringValueDetails("checkout_cta", "blue", {targetingKey: alice, country: IN})
  Prov->>App: POST /ofrep/v1/evaluate/flags/checkout_cta<br/>Authorization: Bearer <client key><br/>{"context":{"targetingKey":"alice","country":"IN"}}
  App->>App: _source_for(): key → environment (401/403 if missing/unknown)
  App->>Map: parse_context(body) → SubjectContext(identifier="alice", traits={country: IN})
  App->>Src: get_flag(subject, "checkout_cta")
  Src->>Src: SDK get_identity_flags("alice", traits) — engine runs in memory
  Src-->>App: FlagView(value="green", variant="green", reason="TARGETING_MATCH; segment=experiment-2-rollout", experiment_id=2, in_experiment=True)
  App->>Map: is_exposure(flag, subject)? → yes
  App->>Src: track_exposure(subject, flag) → SDK buffers a $flag_exposure event
  App->>Map: to_ofrep_result(flag)
  App-->>Prov: 200 {"key":"checkout_cta","value":"green","reason":"TARGETING_MATCH","variant":"green","metadata":{...}}
  Prov-->>Shop: value "green", variant "green"
  Src-->>FS: (within 2 seconds) POST /api/v1/events [{"event":"$flag_exposure",...}]
```

What to notice:

1. **The key selects the environment.** OpenSmith may serve several environments, and the key the app sends picks one.
2. **The engine runs in memory.** Flagsmith isn't called per request: the SDK refreshes the environment document every few seconds in the background.
3. **Exposure tracking never breaks evaluation.** If sending the event fails, the app still gets its flag (see `_record_exposure`).
4. **Events are batched.** The SDK sends them every 2 seconds, and duplicates within a batch are dropped.

---

## 4. The files, one by one

### 4.1 `src/opensmith/mapping.py`: the rules (pure functions)

Read this first. It has no network code at all.

**`SubjectContext`**: who we evaluate for: `identifier` (from `targetingKey`) and `traits` (everything else).

**`FlagView`**: the facts about one evaluated Flagsmith flag that OpenSmith needs: `name`, `enabled`, `value`, `feature_id`, `variant`, `reason`, and experiment info (`experiment_id`, `experiment_name`, `in_experiment`). Why not use the SDK's own `Flag` class? So the rules don't depend on SDK internals, and tests can build flags by hand.

**`parse_context(body)`** turns the request body into a `SubjectContext`:
- The body must be an object with a `context` object. If not, it raises `InvalidContextError`, which `app.py` turns into HTTP 400 `INVALID_CONTEXT`.
- `targetingKey` must be a string if present. An empty one means "anonymous".
- Every other value that is a string, number or boolean becomes a trait. Nested objects and lists are **skipped**, because Flagsmith traits can't hold them.

**`map_reason(flag)`** maps Flagsmith reasons to OFREP's allowed set (`STATIC, TARGETING_MATCH, SPLIT, DISABLED, UNKNOWN`):
- A disabled flag gives `DISABLED`, always.
- `STATIC` or `DEFAULT` give `STATIC`. OFREP has no `DEFAULT`; Flagsmith uses `DEFAULT` when the flag has targeting rules and none matched.
- `TARGETING_MATCH; segment=…` and identity overrides give `TARGETING_MATCH`.
- `SPLIT; weight=…` gives `SPLIT`.
- Anything else gives `UNKNOWN`.

**`has_value` and `typed_value`**:
- A value of `None` or `""` means "no value": an on/off flag.
- A string that holds a JSON **object** is parsed into an object, so `getObjectValue` works. Arrays stay strings, because OFREP object flags must be objects.
- A plain **decimal** string such as `"0.85"` becomes the number `0.85`. Flagsmith stores whole numbers as numbers, but decimals as strings, and an app calling `getNumberValue` needs a number. It only happens when the number converts back to exactly the same text, so `"1.10"` stays a string.

**`to_ofrep_success(flag)`** builds the answer. The rules:

| Case | `value` | `variant` |
|---|---|---|
| No value, on | `true` | `enabled` |
| No value, off | `false` | `disabled` |
| Value, on | the typed value | the variant key, or `default` |
| Value, off | **left out**, so the app uses its code default | `disabled` |

Why is `variant` always set? The official Python OFREP provider crashes without it (it reads `data["variant"]`), although the spec says it's optional. We found this by testing with the real provider.

**`flag_metadata(flag, detail)`**: flat metadata, holding only strings, numbers and booleans, because the spec allows only those: `source`, `flagsmithFeatureId`, `experimentId` and `inExperiment` always; `flagsmithReason`, `segment` and `experimentName` only with `detail`, which the API sets for server-key callers when the environment does not hide sensitive data. Segment and experiment names reveal targeting, so the public key never gets them.

**`is_exposure(flag, subject)`**: true only when all of these hold:
- there is an identifier;
- the flag is enabled;
- it has an experiment;
- this identity is enrolled (`in_experiment`);
- it resolved to a variant.

This copies the rule in Flagsmith's own SDK (`get_experiment_flag`), so OpenSmith's data is as clean as an SDK's.

**`ClientAccess`, `is_visible` and `for_caller`**: what a caller may see. OpenSmith reads flags with a server-side key, but apps call it with the public client-side key, so it applies the limits Flagsmith's own API would apply to that key. `ClientAccess.from_document` reads them from the environment document:
- **server-side-only flags** (`project.server_key_only_feature_ids`) are hidden from client-key callers;
- **"Hide disabled flags from SDKs"** (the environment's setting, or the project's when the environment leaves it unset) hides disabled flags from every caller;
- **"Hide sensitive data"** removes Flagsmith's reason, segment and experiment names from the metadata for every caller (client-key callers never get them);
- **"Persist traits when using client-side SDK keys"** (`allow_client_traits`) off means traits sent with the client key are ignored, as Flagsmith's own API ignores them: they are dropped before evaluation (and from `/track` events);
- **"stop serving flags"** on the organisation means no flags at all.

A server app may call OpenSmith with the server-side key instead; it then sees what a Flagsmith server SDK sees.

### 4.2 `src/opensmith/sources.py`: the Flagsmith side

**`FlagSource` (a Protocol)** is the interface the rest of the code uses: `info`, `ready`, `access`, `get_flag`, `all_flags`, `track_exposure`, `track_event` and `close`. `ready()` says whether the environment document is loaded; until it is, the API answers 503. A Protocol is Python's way to say "anything with these methods". The tests pass a `FakeSource`; production passes a `FlagsmithSource`.

**`EnvironmentInfo`** holds the environment's `name`, `client_key` and `server_key`. `accepts(key)` is true for either key; `is_server_key(key)` says which one the caller used.

**`fetch_environment_info(settings, server_key)`** downloads the environment document once, at start-up, to learn the environment's name and public key. If Flagsmith rejects the key, it raises a clear error that names the setting to fix.

**`FlagsmithSource`** wraps the official SDK. It uses a small subclass, `_AccessAwareFlagsmith`, that keeps the access settings (`ClientAccess`) of each environment document the SDK downloads, because the SDK itself keeps only what it needs to evaluate flags:

```python
Flagsmith(
    environment_key=server_key,
    api_url=settings.api_url,
    enable_local_evaluation=True,           # download the environment document, evaluate in memory
    environment_refresh_interval_seconds=…, # refresh it every N seconds
    enable_analytics=…,                     # send flag usage counts
    enable_events=True,                     # start the event processor (exposures, conversions)
    event_processor_config=EventProcessorConfig(events_api_url=…, flush_interval_seconds=…),
)
```

- `_flags(subject)`: with an identifier it calls `get_identity_flags(identifier, traits)`, so segments and splits apply. Without one it calls `get_environment_flags()`, which gives the defaults.
- `get_flag` returns `None` when the flag doesn't exist. The SDK raises `FlagsmithFeatureDoesNotExistError`, or returns a `DefaultFlag`, and both mean "missing".
- `flag_view(flag)` converts the SDK's `Flag` to our `FlagView`, including its `experiment` metadata.
- `track_exposure` calls the SDK's `track_exposure_event(feature_name, identifier, value=variant, traits, metadata={"experiment_id", "source": "opensmith"})`.
- `track_event` calls the SDK's `track_event(...)` for conversions.
- `close()` flushes buffered events. It's called at shutdown, so no events are lost.

**`Registry`** is the list of environments. `from_settings` makes one `FlagsmithSource` per server key, `find(key)` returns the matching source, and `close()` closes them all.

### 4.3 `src/opensmith/app.py`: the HTTP API

Built with **FastAPI**. `create_app(registry, expose_on_bulk, allow_origins, exposure_log)` returns the app, so tests can build one around a fake registry.

**Helpers:**
- `_presented_key(request)` reads `Authorization: Bearer <key>`, or `X-API-Key: <key>`. These are the two auth schemes in the OFREP spec.
- `_source_for(request, registry)` returns 401 if no key was sent, 403 if the key is unknown, and otherwise a `Caller`: the environment's source, and whether the server-side key was used.
- `_json_body(request)` parses JSON itself, so a bad body gives OFREP's `PARSE_ERROR` instead of FastAPI's generic error.
- `_etag_for(body)` takes the SHA-256 of the canonical JSON (sorted keys), shortens it and quotes it. The same answer always gives the same ETag.
- `_etag_matches(header, etag)` accepts the quoted, bare, weak (`W/`) and `*` forms.
- `ExposureLog` remembers recent exposures (environment, identity, flag, variant) and lets each one through once per `OPENSMITH_EXPOSURE_WINDOW_SECONDS` (default 300). Browsers poll every few seconds and server apps evaluate on every request; Flagsmith counts each identity once anyway, so repeats would only add load. It holds at most 100,000 entries.
- `_record_exposure(...)` calls `track_exposure` inside `try/except`, so tracking can never fail an evaluation.

**Endpoints:**
- `GET /health` returns status, version and environment names. It answers `503` with `status: loading` (and `waitingFor`) until every environment document is loaded, so Docker's health check waits.
- `POST /ofrep/v1/evaluate/flags/{key}`:
  1. authenticate;
  2. parse the context (400 if bad), and drop client traits if the environment forbids them;
  3. get the flag (404 if missing, or hidden from this caller by `is_visible`);
  4. record an exposure if `is_exposure` and the `ExposureLog` has not seen it recently;
  5. answer with `to_ofrep_result`: a success, or a 400 `GENERAL` failure when the engine reports `ERROR; …`.
- `POST /ofrep/v1/evaluate/flags`:
  1. authenticate and parse, as above;
  2. evaluate every flag, keep those `is_visible` to this caller, sorted by name so the ETag is stable;
  3. record exposures if `expose_on_bulk` (before the ETag check, so a new visitor whose flags match a cached copy is still counted; the `ExposureLog` keeps repeats out);
  4. compute the ETag: if it equals `If-None-Match`, answer `304` with no body; otherwise answer `200` with the body and the ETag.
- `POST /opensmith/v1/track` (the extension):
  - `event` must be a non-empty string, and not start with `$`, which Flagsmith reserves.
  - `targetingKey` is required, because Flagsmith joins conversions to exposures by it.
  - `value` must be a primitive, and `traits` and `metadata` must be objects.
  - It answers `202 Accepted`.

**CORS** lets browser apps (the OFREP web provider) call OpenSmith from another origin. It allows the `Authorization`, `X-API-Key`, `Content-Type` and `If-None-Match` headers, and **exposes** `ETag`, because browsers hide response headers unless told otherwise.

**Lifespan:** when the server stops, `registry.close()` flushes events.

**Robustness details.** `tests/test_edge_cases.py` holds a test for each one.
- **Calls into the SDK run in a worker thread** (`run_in_threadpool`). The SDK is synchronous; called directly from an `async` handler, one slow call would freeze every other request.
- **No evaluation before the document is loaded.** `_source_for` answers `503` with `Retry-After: 5` until `source.ready()` is true. Without this, the SDK would fall back to calling Flagsmith once per request (storing every identity there).
- **One exception handler for everything unexpected.** It returns `{"errorDetails": ...}` with status 500, OFREP's `generalErrorResponse`. OFREP providers parse JSON; a text error page would confuse them.
- **Strict JSON.** `loads_strict` (in `mapping.py`) rejects `NaN` and `Infinity`. Python's `json` accepts them, but they aren't JSON: sent on to Flagsmith they would make it refuse a whole batch of events, other users' included.
- **Engine errors.** If Flagsmith's engine reports `ERROR; code=…` for a flag (for example two flags whose segments depend on each other in a circle), `to_ofrep_result` returns an OFREP failure (`GENERAL`) instead of an unreliable value, and `is_exposure` skips it.
- **Request size cap.** Bodies over 64 KB get `413`. Both a declared `Content-Length` and the bytes actually streamed are checked, so one huge request can't exhaust memory.
- **Deep nesting and huge numbers.** `loads_strict` also refuses numbers like `1e400` (they would become infinity) and JSON nested so deep that Python's parser runs out of recursion.
- **Bulk evaluations are not counted in flag analytics.** Browser providers poll every few seconds, so counting them would measure polling, not use.
- **Fail closed.** `FlagsmithSource.ready()` also requires the access settings to have been read from a real document, so OpenSmith answers 503 rather than serve with no restrictions.
- **Limits.** Identifiers up to 2,000 characters, at most 100 traits (names up to 200, text up to 2,000), event names up to 200, flat metadata with at most 50 keys: what Flagsmith accepts, so one bad request can't make it refuse a batch of other users' events.
- **Keys are compared in constant time** (`hmac.compare_digest`).
- **`/track` trims the name before checking it.** That way `" $flag_exposure"` is refused like `"$flag_exposure"`, and an SDK refusal becomes a 400, not a 500.

### 4.4 `src/opensmith/config.py`: settings

`Settings.from_env()` reads environment variables, with defaults, and checks them:
- `FLAGSMITH_API_URL` is required.
- `OPENSMITH_SERVER_KEYS` is required, and each key must start with `ser.`, which catches the common mistake of pasting the client key.

`events_root_from_api_url` handles a detail: the SDK posts events to `<root>v1/events`, so for `http://host/api/v1/` the root is `http://host/api/`.

### 4.5 `src/opensmith/__main__.py`: the command

It reads the settings (exiting with code 2 and a clear message if they are bad), builds the registry and the app, and runs **uvicorn** (the web server). `pyproject.toml` maps the `opensmith` command to `main()`.

### 4.6 Other files

| File | What it is |
|---|---|
| `pyproject.toml` | Package definition, dependencies, and settings for pytest, coverage, ruff and mypy |
| `uv.lock` | Exact dependency versions, so every install is the same |
| `Dockerfile` | OpenSmith image: Python 3.12, uv, non-root user, health check |
| `docker-compose.yml` | Flagsmith (Postgres, migrate, API, task processor) + OpenSmith + five shops. The `app` profile holds the parts that need keys |
| `demo.sh` | One command: start Flagsmith, seed, start the rest. `down` and `reset` stop it |
| `.github/workflows/ci.yml` | CI: quick checks, Go build, full live demo + integration tests |
| `scripts/check.sh` | Every check, locally, in the same order as CI |

---

## 5. Experiments: exposures and conversions

```mermaid
flowchart TB
  E1["Shopper alice opens a shop"] --> E2["Shop: getStringValue('checkout_cta')"]
  E2 --> E3["OpenSmith evaluates: variant green, in experiment 2"]
  E3 --> E4["is_exposure → SDK buffers $flag_exposure(alice, green)"]
  E5["alice clicks Buy"] --> E6["Shop: POST /opensmith/v1/track {event: purchase, targetingKey: alice}"]
  E6 --> E7["SDK buffers purchase(alice)"]
  E4 & E7 --> E8["Every 2 s: POST /api/v1/events to Flagsmith"]
  E8 --> E9["Flagsmith stores events (Postgres warehouse in the demo)"]
  E9 --> E10["Results refresh: join by identifier → n, conversions, lift, chance to win"]
```

Facts about Flagsmith Experimentation that the code relies on, all checked against Flagsmith 2.295.2:

- The environment needs a **warehouse connection**. The demo uses the "Flagsmith database" option (`{"source": "flagsmith_database"}`), which stores events in Flagsmith's own Postgres. Without it, the events API answers 404.
- Multivariate options need a **key** (`green`); otherwise results can't be attributed to a variant.
- A metric is defined as `{"version": 1, "event": "purchase"}`.
- Events from **before** the experiment started are ignored.
- Results are recomputed on request, **at most every 5 minutes** (Flagsmith answers 429 sooner).
- The environment document marks the experiment on the flag, and the SDK tells, per identity, whether it is `in_experiment`.

---

## 6. The tests, and what each one proves

Run them with `uv run pytest`. These are the unit and contract tests: no Docker, about one second.

| File | Proves |
|---|---|
| `tests/test_mapping.py` | Every mapping rule: context parsing, reasons, typed values, the value/variant table, metadata shape, the exposure rule |
| `tests/test_app.py` | The HTTP behaviour: 401/403, key selects the environment, 404/400 bodies, exposures only when they should happen, tracking failure doesn't break evaluation, bulk sorted + ETag + 304, `/track` validation, CORS, shutdown closes sources |
| `tests/test_contract.py` | Responses checked against the **official OFREP OpenAPI schema**: every status the spec gives a body for (200, 400, 404, 500), 304 with no body, and 401/403 codes. One documented fix for the spec's ambiguous `oneOf`. It also checks that the validator really rejects bad bodies |
| `tests/test_access.py` | Flagsmith's access settings read from the environment document and applied to client-key callers (server-side-only flags, hidden disabled flags, client traits, hidden sensitive data, stop serving); no targeting details for the public key; one exposure per visitor, not per poll, including a new visitor behind a 304, retried if sending fails, kept apart per environment key; input limits on identities, traits and `/track`; the `/docs` API description; and guards that fail if an SDK update changes the internals OpenSmith relies on |
| `tests/test_sources.py` | Evaluation through the **real Flagsmith SDK** on a real environment document (offline mode): the segment override by trait, JSON value, missing flag, sticky and even 50/50 split, anonymous users get defaults. Also what is sent to Flagsmith: exposure fields, events, close |
| `tests/test_config.py` | Settings, defaults, and the error messages |
| `tests/test_main.py` | Start-up: bad settings exit with code 2, good settings serve the app, one source per key |
| `tests/test_edge_cases.py` | One test for each edge case: `NaN`/`Infinity`, reserved event names, JSON errors, readiness (503), engine errors, interval settings, start-up failures |
| `tests/conftest.py` | `FakeSource` (records exposures and events) and `demo_flags()` (flags shaped like the demo) |

Integration tests (`tests/integration/test_live.py`) need the demo running (`./demo.sh`), then run `uv run pytest -m integration tests/integration`:

| Test | Proves |
|---|---|
| `test_every_live_response_matches_the_ofrep_spec` | Live responses pass the official schema |
| `test_bulk_etag_gives_304` | Polling is cheap over real HTTP |
| `test_opensmith_agrees_with_flagsmith_for_every_user` | For 40 identities in three countries and all 6 flags, OpenSmith's answer (on or off, and the value, so the variant and the segment override too) equals Flagsmith's own identities API |
| `test_flagsmith_access_settings_apply_to_the_client_key` | Marks a flag server-side only and switches off client traits and on "hide disabled flags" in Flagsmith, then checks that client-key callers lose them and server-key callers do not (then restores everything) |
| `test_every_language_gets_the_same_answers` | The Node.js, Python, Go and .NET OFREP providers get identical flags for 20 users |
| `test_a_change_in_flagsmith_reaches_every_shop` | Switching a flag off in Flagsmith reaches the four server shops within seconds (then restores it) |
| `test_a_decimal_value_reads_the_same_in_every_shop` | `discount_percent` set to `37.5` (Flagsmith stores it as text) reads as the number 37.5 in the Node.js, Python, Go and .NET shops, and all show the same price, $30.63 (37.5% off $49 is a half cent, where languages round differently) |
| `test_shops_read_the_shared_cookie_alike` | All shops decode the shared `shop_user` cookie the same way, survive other apps' messy cookies, and treat malformed ones as a new visitor |
| `test_exposures_and_conversions_count_in_flagsmith_results` | 60 new shoppers across the four server shops (15 of them buying) raise the experiment's visitors by at least 60 and purchases by at least 15 in Flagsmith's own results (other tests may add more). It waits for Flagsmith's 5-minute refresh limit if needed |
| `test_browser.py::test_browser_gets_the_same_flags_as_the_server_shops` | In headless Chromium, the browser shop shows the same values as the Node.js shop for 3 users |
| `test_browser.py::test_browser_follows_a_change_in_flagsmith` | The browser page, never reloaded, drops the banner after the flag is switched off in Flagsmith (the web provider polls with ETag/304) |
| `test_browser.py::test_browser_purchase_is_recorded` | Clicking Buy in the browser records the purchase through `/opensmith/v1/track` |
| `test_browser.py::test_browser_recovers_when_opensmith_is_not_available_at_first` | With OpenSmith refusing the first requests (503, or no connection), the browser page still renders code defaults, then fills in real values |

The browser tests need Playwright. `scripts/check.sh` and CI install it with `uv run --with playwright==1.65.2 python -m playwright install chromium`. Without it, the browser tests are skipped.

The test fixture `tests/fixtures/environment_document.json` is a real environment document exported from the seeded demo, with the key replaced by `test_client_key`.

---

## 7. The demo: seed, shops, traffic

### `scripts/seed.py`

It uses only Python's standard library and Flagsmith's admin REST API:
- It logs in, creating the admin user if this is a fresh Flagsmith.
- It creates an organisation ("OpenSmith"; on the free plan a self-hosted organisation allows one project), a project "OpenSmith Demo", and an environment "Production".
- It creates the flags: `free_shipping_banner` (on), `legacy_search` (off), `discount_percent` (10, and 20 for the `india` segment), `ui_config` (JSON), `maintenance_notice` (has a value, but is off) and `checkout_cta` (multivariate, with variant key `green`).
- It connects the warehouse, creates the `purchase` metric, and creates and **starts** the experiment "Green checkout button" with a 50/50 split.
- It creates a server-side key, then writes `.env.demo` with the keys and ids.
- It is safe to run twice: everything is looked up before it is created.

### The shops (`demo/shop-node`, `demo/shop-python`, `demo/shop-go`, `demo/shop-dotnet`, `demo/shop-web`)

The same small web app, five times. The four server shops each:
- sets the OpenFeature provider to the official OFREP provider for its language, with the client key as a Bearer token;
- reads six flags with standard OpenFeature calls and code defaults (`readFlags`);
- renders `demo/shared/page.html`, the same template for all of them, with the button colour from `checkout_cta`, the banner, the discount, the accent colour from `ui_config`, and a table showing each value;
- serves `GET /api/flags` (JSON, used by the tests and the traffic script) and `POST /buy`, which calls `/opensmith/v1/track` with `purchase`.

None imports a Flagsmith SDK. That is the point.

**The browser shop (`demo/shop-web`)** runs entirely in the browser. There is no server code, only static files that nginx serves:
- `src/app.js` uses the **OpenFeature web SDK** and the **OFREP web provider**. In the browser there is one user, so the context (`targetingKey`, `country`) is set once with `OpenFeature.setContext`. The provider then calls OpenSmith's **bulk** endpoint and keeps every flag in memory, so reading a flag is instant and synchronous.
- It polls every 3 seconds with the last `ETag`. While nothing changes, OpenSmith answers `304` with no body. When a flag changes, the provider fires `ConfigurationChanged` and the page re-renders itself.
- It fills the same `page.html` template in the browser. The Buy button calls `/opensmith/v1/track` with `fetch`.
- `public/config.js` is written when the container starts (`entrypoint.sh`), with OpenSmith's address and the client key. The browser calls OpenSmith directly, which is why OpenSmith allows CORS.
- `npm run build` bundles `src/app.js` with esbuild into `public/app.js`. The Dockerfile does this.

### `scripts/traffic.py`

First it reads the experiment from Flagsmith's API and prints its hypothesis, the flag's variants and split, and the metric. Then, for N shoppers (default 2,000), it takes the four server shops in turn, showing a progress bar:
1. It opens a shop's `/api/flags` with a new user id. This causes an exposure.
2. It "buys" with probability 20% if the user got green and 10% if blue.
3. After all shoppers, it asks Flagsmith to recompute the experiment and prints Flagsmith's numbers: visitors, purchases, lift, the 95% credible interval and chance to win.
4. It compares Flagsmith's interval with the true lift the simulation used (+100% by default) and says whether the true value is inside it.
5. It compares Flagsmith's visitor and purchase counts with what the shops sent. On a fresh demo they are equal; otherwise Flagsmith's totals include earlier traffic, and it says so.

### `scripts/calibrate.py`

Runs the experiment many times, each as a **new** Flagsmith experiment on the same flag, so runs never share data: it completes the running experiment (keeping control), creates and starts a new one with the same hypothesis, metric and 50/50 split, waits for OpenSmith to pick it up, sends seeded shoppers with `traffic.py`'s code, and reads Flagsmith's result. For each run it records whether the counts are exact, whether the true lift is inside the interval, and whether green was called the winner, then prints the rates with 95% (Wilson) intervals. With `--check` it exits 1 unless every count is exact; CI runs it once. At the end it starts a fresh "Green checkout button" experiment and writes its id to `.env.demo`, so the demo works as before.

It waits a fixed time for OpenSmith to see a new experiment rather than asking OpenSmith for the flag, because asking with a test identity would record that identity's exposure and add it to the count.

---

## 8. Running everything

```bash
uv sync                          # install Python dependencies
uv run pytest                    # unit + contract tests (fast)
./scripts/check.sh --quick       # lint, format, types, tests with coverage, demo syntax
./demo.sh                        # whole demo (Docker)
uv run pytest -m integration tests/integration   # after ./demo.sh
python3 scripts/traffic.py       # simulated shoppers + Flagsmith result
./scripts/check.sh               # everything, like CI
./demo.sh down                   # stop
```

To run OpenSmith alone against your own Flagsmith:

```bash
FLAGSMITH_API_URL=http://localhost:8000/api/v1/ OPENSMITH_SERVER_KEYS=ser.xxx uv run opensmith
```

---

## 9. Design questions and answers

**What does OpenSmith do, in one sentence?**
It gives self-hosted Flagsmith an OFREP endpoint, OpenFeature's standard remote protocol, so any OpenFeature app can read Flagsmith flags with the generic OFREP provider for its language instead of a Flagsmith SDK, and it records experiment exposures on the server, so apps in languages whose Flagsmith SDK sends no experiment events (.NET, for example) can take part in Flagsmith A/B tests.

**Why does this matter to Flagsmith?**
Two reasons:
- It answers their open issue #3617 (OFREP support, open since March 2024) today, as a separate service, until Flagsmith ships native OFREP. Their own plan for it (#8434, #8435, #8437) was closed as "not planned" on GitHub on 26 Nov 2026 and moved to their internal tracker.
- It brings A/B testing to apps whose language has no Flagsmith event collection.

**Did you re-implement Flagsmith's targeting?**
No. OpenSmith runs Flagsmith's official Python SDK in local evaluation mode, which uses Flagsmith's own flag engine. The integration test compares OpenSmith with Flagsmith's identities API for 40 identities and all 6 flags.

**What does local evaluation not do?**
It never stores identities or their traits in Flagsmith, so users evaluated through OpenSmith don't appear under Identities, and segments that depend on traits stored in Flagsmith (rather than sent in the request) won't match. Identity overrides apply only if Flagsmith puts them in the environment document (the environment's "use identity overrides in local evaluation" setting); the integration tests don't cover them.

**How fast is it?**
Evaluation happens in memory with no network call per request, because the environment document is cached and refreshed every few seconds. Bulk polling uses ETag/304.

**When is an exposure recorded? Couldn't it be double-counted?**
An exposure is recorded only when the flag is on, the identity is enrolled in a running experiment, it got a variant, and there is a `targetingKey`. That is the same rule as Flagsmith's SDK. OpenSmith then sends each one (identity, flag, variant) at most once every 5 minutes, and nothing on a `304`. Flagsmith counts **unique identities** per variant anyway, so repeats could not inflate results; this only saves load.

**Why does bulk evaluation record exposures?**
Browser and mobile providers fetch all flags at once, so OpenSmith can't know which one the app displayed. Counting at assignment time treats every variant the same, so it doesn't bias the comparison, but it can dilute the measured effect: someone counted as exposed may never reach the checkout. It can be switched off with `OPENSMITH_EXPOSE_ON_BULK=false`.

**Why the `/opensmith/v1/track` extension?**
OFREP has no tracking endpoint yet, so conversions need one call. It's small, documented and separate from the OFREP paths. If OFREP adds tracking, OpenSmith can implement it.

**Why is a disabled flag with a value returned without a value?**
OFREP has a "code default" response for exactly this: the app keeps the default written in its code. That's the safe meaning of "this flag is off".

**What about secrets?**
Apps send the **client-side** key, which is public anyway, and see only what Flagsmith would show that key (see `ClientAccess`). OpenSmith sends its **server-side** keys only to Flagsmith. A server app may present the server-side key to OpenSmith to see server-side-only flags. An unknown key gets 403.

**What did you find while building?**
Two things:
- The official Python OFREP provider (0.3.0) crashes when `variant` is missing, though the spec makes it optional, so OpenSmith always sends one.
- The OFREP OpenAPI schema's `oneOf` for values can never pass strictly, because `codeDefaultFlag` matches everything. The contract tests document this and use `anyOf`, plus their own stricter check.

**How is it tested?**
- 210 unit and contract tests at 99% line and branch coverage, plus strict type checking.
- 14 integration tests against live self-hosted Flagsmith with the real Node.js, Python, Go, .NET and web OFREP providers. The browser shop runs in headless Chromium.
- CI boots the whole demo in GitHub Actions.

**What would you do next?**
- Server-sent events for instant updates.
- An OFREP tracking endpoint when the spec adds one.
- Contributing the endpoint into Flagsmith's API or Edge Proxy itself.

**What is your experiment, and what did it show? (Track 01)**
Hypothesis: a green checkout button gets more purchases than the blue one. The flag `checkout_cta` serves `control` (blue) and `green`, 50/50. The metric is `purchase`, joined to the `$flag_exposure` OpenSmith sends. The shoppers are simulated with a known truth (green 20%, blue 10%: +100%), so the real question is whether measurement through OpenSmith is correct. In the headline run Flagsmith reported +100.0%, 95% credible interval +57% to +143%, and counted exactly the 2,000 visitors and 324 purchases sent. docs/RUNS.md has the raw output of every measured run, and a summary of the runs made before the design was fixed.

**Simulated traffic? How do you know the result is right?**
Because the truth is known, three things can be checked, and were decided before the measured runs: Flagsmith counts exactly what was sent; the true lift lies inside its 95% interval about 95% of the time; and with no real difference (A/A) it calls green the winner in only about 5% of runs. `traffic.py` prints the first two checks after every run, and `calibrate.py` repeats the whole experiment many times, each as a new Flagsmith experiment, and reports the rates.

**Why 2,000 shoppers?**
For 10% against 20%, 2,000 shoppers (about 1,000 per group) gives over 99% power. Earlier, while building, most runs used 600 (93% power). That is not why one of them missed the truth: a 95% interval misses about 1 run in 20 at any sample size. More shoppers only make a weak result less likely.

**Why aren't the groups exactly 50/50?**
Flagsmith assigns each identity by hashing it (with the environment's key), so the split is 50/50 on average but varies by chance; 986 and 1,014 in the headline run is well within it (chi-square p = 0.53). Because the environment's key is new on each fresh demo, the same seed gives different splits on different demos.

**Why Python, and FastAPI?**
Flagsmith's flag engine and official SDK are Python, so using them directly guarantees identical results. FastAPI gives a small, typed HTTP layer.

---

## 10. Try it yourself

Each one takes a few minutes and checks one part of your understanding. Run `uv run pytest` after each.

1. **Find the rule.** Which function decides that `legacy_search` returns `false` with reason `DISABLED`? Change it so off flags give reason `STATIC` and watch which tests fail. Then undo it.
2. **Add a metadata field.** Add `"flagName": flag.name` to `flag_metadata`. Which test fails, and why? (Hint: `test_metadata_is_flat_and_carries_experiment_and_segment` checks the exact dict.)
3. **Trace a request.** Put a `print(subject)` in `evaluate_flag` in `app.py`, run the demo, open the Go shop, and read the log with `docker compose logs opensmith`. What traits arrived?
4. **New flag, no code.** In the Flagsmith dashboard, create a flag `hello_text` with the value `Hi`. Ask OpenSmith for it with `curl`. You didn't change any code. Why does it work? (Hint: the environment document refresh.)
5. **The 304.** Call bulk evaluation twice with `curl -i`, the second time with `-H 'If-None-Match: <etag>'`. What status do you get? Now switch a flag in Flagsmith and repeat.
6. **Break the key.** Send `Authorization: Bearer wrong`. Which function returns 403?
7. **Read the experiment.** Run `python3 scripts/traffic.py --green-rate 0.1 --blue-rate 0.1`. With equal rates, what should "chance to win" be near? (Close to 50%: no real difference.)

---

## 11. Glossary

| Word | Meaning |
|---|---|
| A/B test | Show two versions to two groups of users and measure which does better |
| Bulk evaluation | Evaluating every flag in one request |
| Client-side key | Flagsmith's public environment key, safe in apps |
| Code default | The fallback value written in the app's code |
| Context (evaluation context) | Who a flag is evaluated for: `targetingKey` plus attributes |
| Control | The baseline variant in an experiment (here: blue) |
| Conversion | The success event of an experiment metric (here: `purchase`) |
| CORS | Browser rules for calling another origin; OpenSmith allows it |
| Environment document | Flagsmith's JSON with everything needed to evaluate flags locally |
| ETag / 304 | A fingerprint of a response; "not modified" when it matches |
| Exposure | "This user was shown this variant"; `$flag_exposure` in Flagsmith |
| Flag engine | Flagsmith's code that decides flag values |
| Identity / traits | A user, and facts about them |
| Lift | How much better a variant is than control, in percent |
| Chance to win | Bayesian probability that the variant beats control |
| Credible interval (95%) | The range the true lift lies in with 95% probability, given the data |
| Local evaluation | The SDK decides flags in memory from the environment document |
| Multivariate flag | A flag with several values split by percentage |
| OFREP | OpenFeature Remote Evaluation Protocol: the standard web API for flags |
| OpenFeature | Vendor-neutral standard API and SDKs for feature flags (CNCF) |
| Protocol (Python) | A type that says "anything with these methods" |
| Provider | OpenFeature plug-in for one flag system |
| Segment | A rule over traits that can override flag values |
| Server-side key | Flagsmith's secret key (`ser.…`) that can read the environment document |
| Sticky | The same user always gets the same variant |
| Warehouse | Where Flagsmith stores experiment events |
