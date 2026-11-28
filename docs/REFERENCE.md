# OpenSmith reference

The details behind the [README](../README.md): how to connect apps in each language, every setting, how a Flagsmith flag becomes an OFREP answer, and how OpenSmith behaves under failure.

## Connecting apps

```bash
docker build -t opensmith .
docker run -p 8080:8080 \
  -e FLAGSMITH_API_URL=https://flagsmith.example.com/api/v1/ \
  -e OPENSMITH_SERVER_KEYS=ser.xxxxxxxx \
  opensmith
```

Create the server-side key in Flagsmith under **Environment settings > Keys**. To run it without Docker, use `uv sync && uv run opensmith`.

In your app, point the OFREP provider at OpenSmith with the environment's **client-side** key:

```js
// Node.js
import { OpenFeature } from '@openfeature/server-sdk';
import { OFREPProvider } from '@openfeature/ofrep-provider';
await OpenFeature.setProviderAndWait(new OFREPProvider({
  baseUrl: 'http://localhost:8080',
  headers: [['Authorization', `Bearer ${FLAGSMITH_CLIENT_KEY}`]],
}));
const color = await OpenFeature.getClient().getStringValue('checkout_cta', 'blue', { targetingKey: userId });
```

```python
# Python
from openfeature import api
from openfeature.contrib.provider.ofrep import OFREPProvider
api.set_provider(OFREPProvider(base_url="http://localhost:8080",
                               headers_factory=lambda: {"Authorization": f"Bearer {FLAGSMITH_CLIENT_KEY}"}))
```

```js
// Browser
import { OpenFeature } from '@openfeature/web-sdk';
import { OFREPWebProvider } from '@openfeature/ofrep-web-provider';
await OpenFeature.setContext({ targetingKey: userId });
await OpenFeature.setProviderAndWait(new OFREPWebProvider({
  baseUrl: 'http://localhost:8080',
  headers: [['Authorization', `Bearer ${FLAGSMITH_CLIENT_KEY}`]],
  pollInterval: 30000,   // re-check every 30 s; unchanged flags cost a 304
}));
const banner = OpenFeature.getClient().getBooleanValue('free_shipping_banner', false);
```

```go
// Go
provider := ofrep.NewProvider("http://localhost:8080", ofrep.WithBearerToken(flagsmithClientKey))
openfeature.SetProviderAndWait(provider)
```

```csharp
// .NET
await Api.Instance.SetProviderAsync(new OfrepProvider(new OfrepOptions("http://localhost:8080")
{
    Headers = new Dictionary<string, string> { ["Authorization"] = $"Bearer {flagsmithClientKey}" },
}));
var color = await Api.Instance.GetClient().GetStringValueAsync("checkout_cta", "blue",
    EvaluationContext.Builder().SetTargetingKey(userId).Build());
```

To record a conversion for an experiment metric:

```bash
curl -X POST http://localhost:8080/opensmith/v1/track \
  -H "Authorization: Bearer $FLAGSMITH_CLIENT_KEY" \
  -d '{"event": "purchase", "targetingKey": "alice", "value": 49}'
```

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `FLAGSMITH_API_URL` | required | Flagsmith API base, e.g. `http://flagsmith:8000/api/v1/` |
| `OPENSMITH_SERVER_KEYS` | required | Server-side keys (`ser.…`), comma separated, one per environment |
| `OPENSMITH_REFRESH_SECONDS` | `10` | How often each environment document is refreshed |
| `OPENSMITH_EVENTS_FLUSH_SECONDS` | `2` | How often experiment events are sent to Flagsmith |
| `OPENSMITH_EVENTS_API_URL` | API root | Where events go, if not the same Flagsmith API. Either form works: `…/api/` or `…/api/v1/` |
| `OPENSMITH_EXPOSE_ON_BULK` | `true` | Also record exposures from bulk evaluation (see below) |
| `OPENSMITH_MAX_STALENESS_SECONDS` | `0` | Answer `503` when the environment document is older than this many seconds. `0` means no limit |
| `OPENSMITH_EXPOSURE_WINDOW_SECONDS` | `300` | Send the same exposure (identity, flag, variant) at most once per this many seconds. Flagsmith counts each identity once, so repeats only add load. `0` sends every one |
| `OPENSMITH_ENABLE_ANALYTICS` | `true` | Send flag usage counts to Flagsmith, for single-flag evaluations. Bulk evaluation is not counted, because browser and mobile providers poll it every few seconds, so it would count polls, not use |
| `OPENSMITH_ALLOW_ORIGINS` | `*` | CORS origins for browser apps |
| `OPENSMITH_HOST`, `OPENSMITH_PORT` | `0.0.0.0`, `8080` | Where to listen |

## How a Flagsmith flag becomes an OFREP answer

OFREP requests carry no flag type ([ADR-0003](https://github.com/open-feature/protocol/blob/main/service/adrs/0003-no-flag-type-in-request-or-response.md)), so OpenSmith decides the type from the flag itself:

| Flagsmith flag | OFREP `value` | `reason` | `variant` |
|---|---|---|---|
| On/off flag (no value), on | `true` | from the engine | `enabled` |
| On/off flag (no value), off | `false` | `DISABLED` | `disabled` |
| Flag with a value, on | the value: bool, number, string, or object if it holds a JSON object | from the engine | variant key, `control`, or `default` |
| Flag with a decimal value | a number. Flagsmith stores `0.85` as the string `"0.85"`, and OpenSmith returns a plain decimal as a number when it round-trips exactly. `"1.10"` stays a string | from the engine | as above |

Because Flagsmith stores decimals as text, OpenSmith has to guess: a version-like `"1.5"` also arrives as a number. Give such flags a non-numeric form (`"v1.5"`) if they must stay text.
| Flag with a value, off | *absent*: the app uses its code default | `DISABLED` | `disabled` |
| Unknown flag | `404 FLAG_NOT_FOUND` | | |
| Flag the engine could not evaluate (reason `ERROR; …`, for example a circular dependency) | failure `GENERAL` (400 for a single flag, an error item in bulk), and no exposure | | |

Reasons from the engine map as follows:
- `TARGETING_MATCH; segment=…` and identity overrides become `TARGETING_MATCH`.
- `SPLIT; weight=…` becomes `SPLIT`. (A Flagsmith *experiment* serves its variants through a rollout segment, so the demo's `checkout_cta` comes back as `TARGETING_MATCH`, with `segment=experiment-1-rollout` in the server-key metadata.)
- `STATIC` and `DEFAULT` become `STATIC`, because OFREP has no `DEFAULT`.

`metadata` carries the feature id and, for experiment flags, the experiment id and whether the identity is enrolled. Callers using the server-side key also get Flagsmith's full reason, the segment name and the experiment name, unless the environment has "Hide sensitive data" on; the public client-side key never gets them.

The context maps like this:
- `targetingKey` becomes the Flagsmith identity.
- Every other primitive property becomes a trait.
- Nested objects are skipped, because Flagsmith traits are primitives.
- Without a `targetingKey`, environment defaults are returned and no exposure is recorded.

## Exposures from bulk evaluation

Browser and mobile providers fetch every flag at once and read them locally, so OpenSmith cannot see which flag the app actually showed. With `OPENSMITH_EXPOSE_ON_BULK=true` (the default), a bulk fetch counts as an exposure for each experiment the identity is enrolled in. This is assignment-time exposure, the same for every variant, so it does not bias the comparison. It can dilute the measured effect, though: someone counted as exposed may never reach the page that shows the flag. Set it to `false` if you would rather record exposures only from single-flag evaluation.

## Compared with Flagsmith's planned native OFREP

Flagsmith's own design for native OFREP ([#8435](https://github.com/Flagsmith/flagsmith/issues/8435) for one flag, [#8437](https://github.com/Flagsmith/flagsmith/issues/8437) for bulk; closed as "not planned" on GitHub on 26 Nov 2026 and tracked internally) compares with OpenSmith like this:

| | Flagsmith's design | OpenSmith |
|---|---|---|
| Key the app sends | one flag: the server-side key in `X-API-Key`; bulk: the client-side key | the client-side key for both (`Bearer` or `X-API-Key`), with Flagsmith's client-key access rules applied; a server app may send the server-side key |
| A flag with no value | the flag's enabled state | the flag's enabled state (`true` or `false`) |
| A disabled flag that has a value | not specified in the issues | no value: the app keeps its code default |
| Identities and traits | stored in Flagsmith | not stored: evaluated in memory, as Flagsmith's local evaluation does |
| Bulk `ETag` and `304` | yes | yes |
| `metadata.version` on bulk responses | yes | no |
| `targetingKey`, other context fields as traits, mapped reasons, 404 `FLAG_NOT_FOUND` | yes | yes |
| Experiment exposures and conversions | not covered | recorded |

So an app's OpenFeature code would stay the same if Flagsmith ships native OFREP, but its URL would change, and a few answers could differ (segments on stored traits, and possibly disabled flags with values).

## Robustness

- **Nothing blocks the server.** The Flagsmith SDK is synchronous, so every call into it runs in a worker thread, off the event loop.
- **Apps see what Flagsmith would show them.** Client-key callers never get server-side-only flags, get no disabled flags when the environment hides them, have their traits ignored when "Persist traits when using client-side SDK keys" is off, and never get segment, reason or experiment names in the metadata. "Hide sensitive data" removes those names for every caller.
- **Fail closed.** If the access settings could not be read from the environment document, OpenSmith answers `503` instead of serving with no restrictions.
- **Exposures are sent once per visitor, not on every poll.** Each (environment, identity, flag, variant) goes to Flagsmith at most once per 5 minutes (`OPENSMITH_EXPOSURE_WINDOW_SECONDS`). A visitor seen behind a `304` (for example after a new login in the same browser) is still recorded. If sending fails, the next request tries again.
- **Limits that match Flagsmith.** Identifiers up to 2,000 characters; at most 100 traits, names up to 200 characters and text values up to 2,000; `/track` event names up to 200 characters and flat metadata with at most 50 keys. A bad value gets a `400` here instead of making Flagsmith refuse a whole batch of other users' events.
- **Keys are compared in constant time**, so response times don't reveal how much of a key matched.
- **The server-side key is refused from browsers**: a request that carries it from another site's page (an `Origin` header that isn't OpenSmith's own host) gets `403`.
- **OpenSmith only answers from a loaded environment document.** Until the document is loaded, evaluations get `503` with `Retry-After`, and `/health` reports `loading`, so Docker waits. This also stops the SDK falling back to a remote call per request.
- **Every error is JSON.** Unexpected errors return OFREP's `generalErrorResponse`, never a text page.
- **Bad input gets a clear error.**
  - `NaN` and `Infinity` are rejected as `PARSE_ERROR`, because they aren't JSON and Flagsmith would refuse the whole event batch.
  - Refresh and flush intervals must be above zero.
  - A wrong or unreachable key at start-up prints one clear line and exits with code 2.

## Interoperability notes found while building

- **Python provider:** the official Python OFREP provider (`openfeature-provider-ofrep` 0.3.0) fails with `KeyError: 'variant'` when a response has no `variant`, although the spec makes it optional. OpenSmith always sends a variant.
- **The spec's value schema:** in the OFREP `openapi.yaml`, the value types of `evaluationSuccess` sit in a `oneOf` that includes `codeDefaultFlag`, an object with no required properties. That schema matches every response, so under a strict `oneOf` no valid response passes. The contract tests read that union as `anyOf` and add a stricter type check of their own (see `tests/test_contract.py`).

## Running it in production

- **One process holds its own state.** Exposure de-duplication is in memory, per process; with several replicas each sends its own exposures (Flagsmith still counts each identity once).
- **Events are buffered.** The Flagsmith SDK keeps up to 1,000 events between flushes (every 2 seconds by default) and drops the oldest if Flagsmith is unreachable for long.
- **A stale document keeps serving, within limits.** If Flagsmith goes down after start-up, OpenSmith keeps answering from the last environment document it downloaded, as Flagsmith's SDKs do. Set `OPENSMITH_MAX_STALENESS_SECONDS` to answer `503` once the document is older than that. If Flagsmith rejects the server-side key (it was revoked), that environment answers `503` until OpenSmith is restarted with a valid key.
- **`/track` is open to anyone with the public key**, as Flagsmith's own client SDKs are. Put a rate limit in front of OpenSmith if that matters, and send conversions from your servers with the server-side key where you can.
- **`/docs` and `/health`** are always on; `/health` lists the environment names.
