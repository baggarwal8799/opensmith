# Manual test checklist

This checklist walks through everything OpenSmith does, by hand, with the result you should see at each step. It takes about 30 minutes. Tick each box as you go.

Every expected result below was observed on a real run of the demo. The only things that differ between machines are the keys, the visitor ids and which users land on the green button.

---

## 0. Before you start

- [ ] Docker is running (`docker info` works). You also need Python 3.11+ and `curl`.
- [ ] Only for section 11, the automated checks: [uv](https://docs.astral.sh/uv/getting-started/installation/) and Node.js 20+.
- [ ] Ports 8000, 8080 and 3001-3005 are free. If one is taken, see "Other ports" at the end.
- [ ] You are in the `opensmith` folder.

## 1. Start everything

```bash
./demo.sh
```

- [ ] It ends with **"OpenSmith demo is running."** and a list of links. The first run downloads images, so allow a few minutes.
- [ ] The file `.env.demo` now exists. It holds the demo's keys; it is git-ignored and never pushed.

Set three shell variables for the `curl` steps below:

```bash
CK=$(grep FLAGSMITH_CLIENT_KEY .env.demo | cut -d= -f2)
H="Authorization: Bearer $CK"
SH="Authorization: Bearer $(grep OPENSMITH_SERVER_KEYS .env.demo | cut -d= -f2)"
```

## 2. OpenSmith is up

- [ ] `curl -s http://localhost:8080/health` returns `{"status":"ok","version":"0.1.0","environments":["Production"]}`.
- [ ] Open http://localhost:8080/docs in a browser. You see OpenSmith's interactive API page, listing the two OFREP endpoints and `/opensmith/v1/track`.
- [ ] Click **Authorize**, paste the client key (`echo $CK`) under **BearerAuth**, and close the dialog. Open `POST /ofrep/v1/evaluate/flags/{key}`, click **Try it out**, type `discount_percent` as the key, keep the example body, and click **Execute**: the response is `200` with `"value":20`.

## 3. The five shops (browser)

Open each one in its own tab:

| Shop | Link |
|---|---|
| Node.js | http://localhost:3001/?country=IN |
| Python | http://localhost:3002/?country=IN |
| Go | http://localhost:3003/?country=IN |
| .NET | http://localhost:3005/?country=IN |
| Browser (runs in your browser) | http://localhost:3004/?country=IN |

On **each** page check:
- [ ] The header says "Served by <language> · OpenFeature + OFREP".
- [ ] A green **"Free shipping on every order today"** banner.
- [ ] Price **$39.20**, with $49.00 struck through, and **"20% off for you"**. That is the `india` segment.
- [ ] A **Buy now** button, either blue or green. That is your A/B variant.
- [ ] The table at the bottom shows:
  - `free_shipping_banner true`;
  - `discount_percent 20`;
  - `ui_config accent #2563eb`;
  - `maintenance_notice (code default: empty)`;
  - `checkout_cta blue (variant control)` or `green (variant green)`, followed by ", in experiment".
- [ ] The button colour matches the variant: **green for `green`, blue for `control`**.

Then:
- [ ] **Reload the page.** The Visitor id stays the same, and so does the button colour.
- [ ] **Click Buy now.** The message "Thanks! Your purchase was recorded for the experiment." appears, and the Visitor id does not change.
- [ ] **Change the country.** Edit the address to `?country=US`. The discount becomes **10%** and the price **$44.10**.
- [ ] **Pick your own user.** Add `&user=alice` to the address, for example http://localhost:3001/?user=alice&country=IN. All five shops show the same variant for `alice`. Try a few names: some get green and some get blue, but a name always gets the same colour.

## 4. Flag types through OFREP (terminal)

These are the calls any OpenFeature OFREP provider makes. Each line gives the command, then what to expect.

```bash
# Segment targeting: India gets 20
curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/discount_percent -H "$H" \
  -d '{"context":{"targetingKey":"alice","country":"IN"}}'
```
- [ ] `"value":20` and `"reason":"TARGETING_MATCH"`. The metadata has no segment name: the public client-side key never sees targeting details.
- [ ] Run the same command with `-H "$SH"` (the server-side key, as a server app would): the metadata now also has `"segment":"india"` and Flagsmith's full reason.

```bash
# Default: US gets 10
curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/discount_percent -H "$H" \
  -d '{"context":{"targetingKey":"alice","country":"US"}}'
```
- [ ] `"value":10` and `"reason":"STATIC"` (Flagsmith's `DEFAULT`; OFREP has no such reason).

```bash
curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/free_shipping_banner -H "$H" -d '{"context":{"targetingKey":"alice"}}'
```
- [ ] On/off flag, on: `"value":true`, `"reason":"STATIC"`, `"variant":"enabled"`.

```bash
curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/legacy_search -H "$H" -d '{"context":{"targetingKey":"alice"}}'
```
- [ ] On/off flag, off: `"value":false`, `"reason":"DISABLED"`.

```bash
curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/maintenance_notice -H "$H" -d '{"context":{"targetingKey":"alice"}}'
```
- [ ] A flag with a value that is switched off: there is **no `"value"` at all**, and `"reason":"DISABLED"`. The app keeps its code default.

```bash
curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/ui_config -H "$H" -d '{"context":{"targetingKey":"alice"}}'
```
- [ ] JSON value: `"value":{"accent":"#2563eb","showReviews":true,"maxItems":12}`, a real object, not a string.

```bash
# The A/B test flag for a few users
for u in alice bob carol dave; do
  curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/checkout_cta -H "$H" -d "{\"context\":{\"targetingKey\":\"$u\"}}"; echo
done
```
- [ ] Each answer is `"value":"blue","variant":"control"` or `"value":"green","variant":"green"`.
- [ ] The metadata includes `"experimentId"` and `"inExperiment":true` (the experiment's name only with the server-side key).
- [ ] Run the loop again: every user gets the same answer as before.

## 5. Bulk evaluation and ETag (what browser apps use)

```bash
curl -s -D - -o /tmp/bulk.json -X POST localhost:8080/ofrep/v1/evaluate/flags -H "$H" -d '{"context":{"targetingKey":"alice","country":"IN"}}'
python3 -m json.tool /tmp/bulk.json
```
- [ ] The headers show `HTTP/1.1 200 OK` and an `etag: "…"` header.
- [ ] The body (`/tmp/bulk.json`) lists all 6 flags, sorted by name.

Copy the etag value **including** its double quotes (for example `"8d59f93f…"`), then:

```bash
curl -s -o /dev/null -w "%{http_code}\n" -X POST localhost:8080/ofrep/v1/evaluate/flags -H "$H" \
  -H 'If-None-Match: <paste the etag here, quotes included>' -d '{"context":{"targetingKey":"alice","country":"IN"}}'
```
- [ ] It prints `304`: nothing changed, so there is no body to download.

## 6. Errors are clear and follow the spec

| Command | Expected |
|---|---|
| `curl -s -w " %{http_code}" -X POST localhost:8080/ofrep/v1/evaluate/flags/nope -H "$H" -d '{"context":{}}'` | `"errorCode":"FLAG_NOT_FOUND"` and `404` |
| `curl -s -w " %{http_code}" -X POST localhost:8080/ofrep/v1/evaluate/flags/nope -d '{"context":{}}'` | Asks for the key, `401` |
| `curl -s -w " %{http_code}" -X POST localhost:8080/ofrep/v1/evaluate/flags/nope -H "Authorization: Bearer wrong" -d '{"context":{}}'` | "does not match any Flagsmith environment", `403` |
| `curl -s -w " %{http_code}" -X POST localhost:8080/ofrep/v1/evaluate/flags/x -H "$H" -d '{oops'` | `"errorCode":"PARSE_ERROR"`, `400` |
| `curl -s -w " %{http_code}" -X POST localhost:8080/ofrep/v1/evaluate/flags/x -H "$H" -d '{"context":{"targetingKey":5}}'` | `"errorCode":"INVALID_CONTEXT"`, `400` |
| `python3 -c "print('{\"context\":{\"pad\":\"' + 'x'*70000 + '\"}}')" > /tmp/big.json; curl -s -w " %{http_code}" -X POST localhost:8080/ofrep/v1/evaluate/flags -H "$H" --data-binary @/tmp/big.json` | "over 65536 bytes", `413` |

- [ ] All six behave as listed.

## 7. Recording purchases (`/opensmith/v1/track`)

| Command | Expected |
|---|---|
| `curl -s -w " %{http_code}" -X POST localhost:8080/opensmith/v1/track -H "$H" -d '{"event":"purchase","targetingKey":"alice","value":49}'` | `{"accepted":true}` `202` |
| `curl -s -w " %{http_code}" -X POST localhost:8080/opensmith/v1/track -H "$H" -d '{"event":"$flag_exposure","targetingKey":"alice"}'` | "reserved by Flagsmith", `400` |
| `curl -s -w " %{http_code}" -X POST localhost:8080/opensmith/v1/track -H "$H" -d '{"event":"purchase"}'` | `TARGETING_KEY_MISSING`, `400` |

- [ ] All three behave as listed.

## 8. A change in Flagsmith reaches every app

Open the Flagsmith dashboard at http://localhost:8000 and log in with `admin@example.com` / `OpenSmith-Demo-2026!`. Go to **OpenSmith Demo > Production > Features**.

- [ ] You see the 6 flags: `checkout_cta`, `discount_percent`, `free_shipping_banner`, `legacy_search`, `maintenance_notice`, `ui_config`.
- [ ] Keep the **browser shop** (port 3004) open in another tab. Switch `free_shipping_banner` **off** in the dashboard and confirm the dialog.
  - [ ] Within about 10 seconds, the browser shop drops the banner **by itself, without a reload**. OpenSmith refreshes from Flagsmith every 5 s and the browser polls every 3 s.
  - [ ] Reload the Node.js, Python, Go and .NET shops: their banner is gone, and the table says `free_shipping_banner false`.
- [ ] Switch it back **on**. The banner returns everywhere.
- [ ] Click `discount_percent`, set the value to `15`, and save. On `?country=US` every shop shows **15% off** and **$41.65**. India still shows 20%, because the segment overrides it.
- [ ] **A decimal.** Set `discount_percent` to `37.5`. On `?country=US`, all five shops show **37.5% off** and the same price, **$30.63**. Flagsmith stores 37.5 as text; OpenSmith serves it as a number, and every language rounds the half cent the same way.
- [ ] Set `discount_percent` back to `10`.

## 8b. Flagsmith's access settings apply to apps

Apps call OpenSmith with the public client-side key, so they must see only what Flagsmith would show that key.

| In the Flagsmith dashboard | Then run | Expected |
|---|---|---|
| Open the `ui_config` flag, go to **Settings**, turn on **Server-side only** and save | `curl -s -w " %{http_code}" -X POST localhost:8080/ofrep/v1/evaluate/flags/ui_config -H "$H" -d '{"context":{"targetingKey":"alice"}}'` | within about 10 s: `FLAG_NOT_FOUND`, `404` |
| (same) | the same command with `-H "$SH"` (the server-side key) | `200` and the JSON value: server apps still see it |
| **Environment Settings > SDK Settings**: turn off **Persist traits when using client-side SDK keys** (Flagsmith then ignores traits sent with the client-side key) | `curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags/discount_percent -H "$H" -d '{"context":{"targetingKey":"alice","country":"IN"}}'` | `"value":10`: the country trait is ignored, so the India segment doesn't match. With `-H "$SH"` it is still `20` |
| Same page: set **Hide disabled flags from SDKs** to **Enabled** | `curl -s -X POST localhost:8080/ofrep/v1/evaluate/flags -H "$H" -d '{"context":{"targetingKey":"alice"}}'` | `legacy_search` and `maintenance_notice` (both off) are no longer listed |

- [ ] All four behave as listed.
- [ ] Undo all three settings. The commands give their earlier answers again within about 10 seconds.

## 9. The A/B test result in Flagsmith

```bash
python3 scripts/traffic.py
```

- [ ] It first prints the experiment as Flagsmith defines it: **hypothesis** "A green checkout button gets more purchases than the blue one", **flag** `checkout_cta` with `control = blue 50%, green = green 50%`, and **metric** `purchase, should increase`.
- [ ] It sends 2,000 simulated shoppers through the Node.js, Python, Go and .NET shops (about a minute) and prints a table per shop and variant.
- [ ] It then prints **"What Flagsmith Experimentation reports for 'Green checkout button'"**: visitors and purchases for `control` and `green`, then `green: lift +…% (95% credible interval …), chance to beat control …`. Green should win clearly: the simulated shoppers buy 20% of the time on green and 10% on blue.
- [ ] A line says whether the true lift (+100%) is inside Flagsmith's interval. On a fresh demo (only `traffic.py` has sent shoppers), a last line says Flagsmith **counted exactly** the visitors and purchases this run sent. After the earlier sections, it says instead that Flagsmith's totals include other traffic; that is expected, because the clicks in sections 3 and 8 are in the experiment too.
  - If it says Flagsmith has no result yet, or that its latest result was computed **before** these shoppers: Flagsmith recomputes results at most every 5 minutes, so wait and run it again.
- [ ] In the dashboard, open **Experiments > Green checkout button**. The hypothesis, the 50/50 rollout, "Users enrolled", "Winning variation", "Chance to be best", "Lift vs control" and the credible interval in the variant table match what the script printed.
- [ ] **Optional, an A/A test** (about 6 minutes): `./demo.sh reset && ./demo.sh`, then `python3 scripts/traffic.py --green-rate 0.1 --blue-rate 0.1 --seed 1`. Both groups now buy at 10%, so Flagsmith should show no clear winner, with a credible interval that includes 0%.
- [ ] **Optional, repeated experiments** (about 2 minutes per run): `python3 scripts/calibrate.py --runs 3`. Each run is a new Flagsmith experiment; every line should say `yes` under "counts exact". At the end it prints the rates and starts a fresh "Green checkout button" experiment for the demo.

None of those shoppers' apps has a Flagsmith SDK. Every exposure and purchase went through OpenSmith.

## 10. When OpenSmith is down, apps keep working

```bash
docker compose -p opensmith --profile app stop opensmith
```

- [ ] Reload the Node.js, Python, Go and .NET shops. Each page still loads, within about 2 seconds, with the **code defaults**: no banner, no discount ($49.00), a blue button.
- [ ] Click **Buy now**. The message says **"Not recorded"** instead of crashing.
- [ ] Open the browser shop in a new private window. It shows the code defaults instead of hanging on "Loading…".
- [ ] `curl -s localhost:8080/health` fails, because OpenSmith is stopped.

```bash
docker compose -p opensmith --profile app start opensmith
```

- [ ] After a few seconds, `curl -s localhost:8080/health` says `"ok"` again.
- [ ] Reload the shops: the banner, the 20% and your variant are back. The browser shop fills in by itself.

## 11. The automated checks

```bash
./scripts/check.sh
```

- [ ] It ends with **"All checks passed."** It runs:
  - format and lint;
  - strict types;
  - 210 unit and contract tests, at 99% line and branch coverage;
  - the Go build;
  - starting the demo, or reusing it, and re-seeding it (for a completely clean slate, run `./demo.sh reset` first);
  - 14 live integration tests, including the browser shop in headless Chromium;
  - the traffic simulation.

The first run downloads a headless Chromium.

## 12. Clean up

```bash
./demo.sh down     # stop, keep the data
./demo.sh reset    # stop and delete the demo data and .env.demo
```

- [ ] `docker ps` no longer lists any `opensmith-…` containers.

---

### Other ports

If a port is busy, start the demo on other ports and use them in the links above:

```bash
FLAGSMITH_PORT=8100 OPENSMITH_PORT=8180 SHOP_NODE_PORT=3101 SHOP_PYTHON_PORT=3102 \
SHOP_GO_PORT=3103 SHOP_WEB_PORT=3104 SHOP_DOTNET_PORT=3105 ./demo.sh
```

For the integration tests and `traffic.py`, export the same variables in that shell first.
