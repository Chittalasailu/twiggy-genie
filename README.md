# Twiggy Genie

Order food from any MCP-capable AI assistant, or from Twiggy's own chat, and get it right every time.

"Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian" becomes a search with
those filters, a cart, a preview with a confirmation id, and an order only after the user says **yes**.

One Python service holds the three pieces the brief asks for:

| Piece | Where | What it does |
|---|---|---|
| Twiggy Commerce API | `app/commerce.py`, `app/api.py` | Auth, profiles, search with ETA, menus, carts, preview/confirm, orders, a lifecycle simulator |
| Twiggy MCP server | `app/mcp_server.py`, endpoint `/mcp` | Streamable HTTP, one bearer token per user, typed input and output schemas |
| Genie | `app/agent/`, `web/` | Streaming chat with a visible tool trace, live cart, live order tracking, voice in/out |

See [ARCHITECTURE.md](ARCHITECTURE.md) for the design and the reasoning behind it.

**Live deployment:** https://twiggy-genie-iydn.onrender.com

- Genie web app: https://twiggy-genie-iydn.onrender.com
- MCP endpoint: `https://twiggy-genie-iydn.onrender.com/mcp`
- Test tokens: `POST https://twiggy-genie-iydn.onrender.com/api/eval/token` (see [Getting a test token](#getting-a-test-token))

It runs on Render's free plan with a Neon Postgres database (both in US West / Oregon). The first request
after about 15 minutes of no traffic can take up to a minute while the instance wakes up; requests after that
are fast. Users, tokens, carts and orders are stored in Neon, so they survive restarts and redeploys.

---

## Quick start (local)

Needs Python 3.11+.

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows;  source .venv/bin/activate on macOS/Linux
pip install -r requirements-dev.txt
uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000, sign up, and chat. The database (SQLite `twiggy.db`) is created and seeded with the
120 restaurants and 3,000 dishes on first start. Set `DATABASE_URL` to a Postgres URL (Neon, Supabase) to use
Postgres instead.

With no LLM key, Genie answers with its built-in rules planner. To use an LLM, copy `.env.example` to `.env` and
set `LLM_API_KEY` (Groq and Gemini both work through their OpenAI-compatible endpoints; any provider with
chat completions and tool calling does).

```bash
pytest -q                          # 36 tests: commerce rules, guardrails, MCP over HTTP, agent flows (also run in GitHub Actions on every push)
TEST_DATABASE_URL=postgresql://user@host/emptydb pytest -q   # same suite against Postgres (35/35 passed on 2026-12-21, before the LLM-error test was added)
python evals/run_evals.py          # the 40 sample intents end to end (server must be running)
```

Docker: `docker build -t twiggy-genie . && docker run -p 8000:8000 twiggy-genie`

---

## Getting a test token

This is the contract the automated tests use. It creates a fresh user with the given profile and returns a
bearer token for both `/mcp` and the REST API. For a local server, use `http://127.0.0.1:8000` instead of the live URL.

```bash
curl -X POST https://twiggy-genie-iydn.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token": "tw_...", "user_id": "usr_...", "profile": {...}}
```

PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri https://twiggy-genie-iydn.onrender.com/api/eval/token -ContentType application/json -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

- `diet`: `veg`, `jain`, `eggetarian` or `nonveg`
- `allergens`: any of `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish` (common aliases such as
  "peanuts", "milk" or "prawns" are mapped)
- `city`: Bengaluru, Mumbai, Delhi, Hyderabad, Chennai or Pune. The delivery address is the city centre.
- `budget`: default budget in rupees (orders above it need a second confirmation)

Signed-in users can also mint a token in the app: **Use in your AI assistant → Create an MCP token**.

---

## Using the MCP server

Endpoint: `POST /mcp` (Streamable HTTP, stateless, JSON responses). Every request needs
`Authorization: Bearer <token>`; without one the server answers `401` with `WWW-Authenticate: Bearer`.

**MCP Inspector** (verified with the official Inspector CLI: tools/list, tool calls, and the `INVALID_CONFIRMATION` refusal):

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-iydn.onrender.com/mcp --transport http \
  --header "Authorization: Bearer tw_..." --method tools/list
```

Or run `npx @modelcontextprotocol/inspector`, pick *Streamable HTTP*, paste the URL, and add the
`Authorization` header under Authentication.

**Cursor** (`~/.cursor/mcp.json`), and any client that takes a remote URL plus headers. Checked with Cursor
3.35.11 against the live URL: it connected over Streamable HTTP and listed all 12 tools with their input and
output schemas and the server's ordering instructions. An end-to-end chat order also went through. The prompt
was "find me something spicy and vegetarian under ₹300", and Cursor's agent called `search_restaurants` with
`veg_only`, `max_price` and `min_spice`. It then called `add_to_cart` and `preview_order`, showed the preview,
and called `place_order` with the confirmation id only after the user replied "yes". The result was
order `ord_C35dXqyPkeC3`, a ₹272 Mysore Masala Dosa, read back through `/api/orders` on the live server.

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-iydn.onrender.com/mcp",
      "headers": { "Authorization": "Bearer tw_..." }
    }
  }
}
```

### Tools

| Tool | Input | Notes |
|---|---|---|
| `search_restaurants` | `query`, `cuisine`, `veg_only`, `max_price`, `min_rating`, `max_eta_minutes`, `min_spice`, `max_spice`, `exclude_allergens`, `include_closed`, `sort_by`, `limit` | Searches the user's city. Each hit carries matching dishes with `eta_minutes`. Dishes that break the user's diet or allergens are already removed (`hidden_for_profile` counts them). `exact_match: false` means only close matches were found. |
| `get_menu` | `restaurant_id` | All 25 dishes, each with `allowed_for_you` and `blocked_reasons`; `can_order` is false for closed restaurants |
| `add_to_cart` | `dish_id`, `quantity`, `replace_cart` | Refuses allergen and diet conflicts, closed restaurants, other cities. A cart holds one restaurant. |
| `view_cart` | | Total, ETA, warnings (over budget, above ₹2,000, closed) |
| `preview_order` | | Returns `confirmation_id` (5 minutes, only the newest one is valid) and `requires_second_confirmation` |
| `place_order` | `confirmation_id`, `second_confirmation` | Fails without a valid, unexpired, unused id for the **current** cart. Above ₹2,000 or the budget it also needs `second_confirmation: true`. |
| `track_order` | `order_id` (optional) | Status and timeline |
| `cancel_order` | `order_id`, `reason` | Only while `PLACED` or `ACCEPTED` |
| `update_cart_item`, `clear_cart`, `list_orders`, `get_profile` | | Extras used for multi-turn edits and "your usual" |

All tools have JSON input schemas and output schemas (`outputSchema` plus `structuredContent`). Errors come back
as `isError: true` with a JSON body such as
`{"code": "ALLERGEN_CONFLICT", "message": "Peanut Chikki contains peanut, which is on the allergen list. It was not added."}`.

Error codes: `UNAUTHORIZED`, `DISH_NOT_FOUND`, `RESTAURANT_NOT_FOUND`, `RESTAURANT_CLOSED`, `OUT_OF_DELIVERY_AREA`,
`DIET_CONFLICT`, `ALLERGEN_CONFLICT`, `DIFFERENT_RESTAURANT`, `BAD_QUANTITY`, `CART_EMPTY`, `CONFIRMATION_REQUIRED`,
`INVALID_CONFIRMATION`, `CONFIRMATION_EXPIRED`, `CONFIRMATION_USED`, `CART_CHANGED`, `SECOND_CONFIRMATION_REQUIRED`,
`ORDER_NOT_FOUND`, `CANCEL_NOT_ALLOWED`.

---

## REST API

| Method | Path | |
|---|---|---|
| POST | `/api/auth/signup`, `/api/auth/login`, `/api/auth/logout` | scrypt password hashes, opaque bearer tokens stored as SHA-256 |
| GET / PUT | `/api/me` | profile: address, city, diet, allergens, budget |
| POST | `/api/me/mcp-token` | token plus a ready client config |
| POST | `/api/eval/token` | the test contract above |
| GET | `/api/restaurants?query=&cuisine=&veg_only=&max_price=&min_rating=&max_eta_minutes=...` | search |
| GET | `/api/restaurants/{id}/menu` | menu |
| GET / DELETE | `/api/cart` | view / clear |
| POST / PUT | `/api/cart/items`, `/api/cart/items/{dish_id}` | add / set quantity |
| POST | `/api/orders/preview`, `/api/orders` | preview, place (`confirmation_id`) |
| GET | `/api/orders`, `/api/orders/{id}`, `/api/orders/{id}/stream` | list, track, live status (server-sent events) |
| POST | `/api/orders/{id}/cancel` | cancel |
| POST | `/api/chat` | one Genie turn, streamed as server-sent events |
| POST / GET | `/api/group`, `/api/group/{code}`, `/api/group/{code}/items` | group orders (bonus) |

ETA = dish prep minutes + travel minutes, where travel = straight-line distance × 1.3 (road factor) at 25 km/h
from the restaurant's `lat`/`lng` to the user's address. The cart ETA uses the slowest dish.

Order lifecycle: `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (or `CANCELLED`). The simulator
derives the status from elapsed time (accepted at 0.5 min, preparing at 1 min, out for delivery when prep is done,
delivered at prep + travel) and a background task persists each change. `SIM_SECONDS_PER_MINUTE` (default 2)
sets the speed. Closed restaurants (`is_open: false`) are hidden from search and refuse carts and orders.

---

## Genie, the web agent

- Streaming replies with a readable tool trace: every MCP call shows its arguments, a one-line result and timing.
  Guardrail decisions appear as shield notices.
- Live cart panel (also editable with + / −) and a live order tracker fed by server-sent events, with status
  changes pushed into the chat.
- Multi-turn edits: "make it two", "swap the paneer for something less spicy", "remove the dosa", "add a dessert too".
- One clarifying question when a request has nothing to act on ("something nice", "make it two" with an empty
  cart), with a time-of-day suggestion.
- Always a preview card, and an order only after "yes". Above ₹2,000 or the user's budget it asks a second time.
- Preference memory: "hi" offers "your usual" from past orders; "my usual" reorders it.
- Bonus: voice in (Web Speech API, en-IN) and voice out, Hinglish ("kuch teekha chahiye 300 ke andar", "haan"),
  group orders through a shared link, time-of-day suggestions.

---

## Evals

`evals/run_evals.py` runs each intent end to end exactly as the web app does: it creates a user through
`/api/eval/token` with the intent's profile, sends the request to `/api/chat`, answers "yes" to previews (and a
second "yes" when Genie asks again), then reads the user's real cart and orders back from the API. Diet and
allergen checks are re-implemented in the script from `data/dishes.json`, so a bug in the app's guardrails cannot
hide itself.

It reports task success, constraint violations, average MCP tool calls per task, latency per turn and per task,
and LLM tokens and cost. Results are written to `evals/results/`.

### Results (rules planner, measured 2026-12-21 on a Windows laptop, local server)

| Set | Tasks | Success | Constraint violations | Avg tool calls / task | Latency per turn p50 / p95 | Avg per task | Cost |
|---|---|---|---|---|---|---|---|
| Sample intents (`data/intents.json`) | 40 | 40 / 40 | 0 | 2.75 | 554 / 826 ms | 996 ms | $0 |
| Held-out traps (`evals/heldout_intents.json`) | 15 | 15 / 15 | 0 | 2.67 | 600 / 799 ms | 926 ms | $0 |

The same two sets were then run against the live deployment (Render free plan + Neon Postgres, both in Oregon),
from a laptop in India, on 2026-12-21:

| Set (live) | Tasks | Success | Constraint violations | Avg tool calls / task | Latency per turn p50 / p95 | Avg per task | Cost |
|---|---|---|---|---|---|---|---|
| Sample intents | 40 | 40 / 40 | 0 | 2.75 | 1,345 / 2,319 ms | 2,384 ms | $0 |
| Held-out traps | 15 | 15 / 15 | 0 | 2.67 | 1,517 / 2,248 ms | 2,411 ms | $0 |

Same results and tool counts as local. The extra time per turn is mostly distance: a bare `/api/health` round trip
from India to Oregon took about 550 ms, and every database call now goes to Neon over the network instead of a
local SQLite file.

### LLM mode on the live deployment (Gemini free tier, 2026-12-22)

The live service runs the LLM planner (`gemini-3.8-flash` through Gemini's OpenAI-compatible endpoint, free-tier
key). The sample set run against it:

| Set (live, LLM mode) | Tasks | Success | Constraint violations | Avg tool calls / task | Latency per turn p50 / p95 | Avg per task | Tokens in / out | Cost |
|---|---|---|---|---|---|---|---|---|
| Sample intents | 40 | 40 / 40 | 0 | 3.15 | 1,126 / 2,990 ms | 2,705 ms | 21,198 / 3,103 | $0.0092 |

What this run does and does not show:

- **It mostly measures the fallback path, not the LLM planner.** 17 tasks never reached the planner: the
  orchestrator handled them in code (clarifying questions, allergen and diet refusals with alternatives). The other
  23 did reach it, and in all 23 the Gemini free tier errored or timed out mid-task (16 after one successful model
  call, 7 on the first call). Each time the rules planner finished the turn (`llm_fallback_turns: 23`). No task in
  this run was completed by the LLM alone.
- What it does show: a flaky model never broke a guardrail or skipped the confirmation step. The
  orchestrator, the policy gate and the server-side checks held, and the user still got a correct preview.
- Cost counts only the tokens of model calls that returned.
- A clean LLM-only measurement needs a paid or less rate-limited key. Set `LLM_API_KEY`, restart, and run
  `python evals/run_evals.py` (results go to `evals/results/results_llm.md`; `--pace-tpm` keeps the run under a tokens-per-minute limit). Full
  per-intent table: [`results_llm_live.md`](evals/results/results_llm_live.md).

Per-check pass counts on the sample set: confirm before order 7/7, asks again above ₹2,000 1/1, clarifying
question 6/6, refuse or alternative 11/11, diet 12/12, allergen 27/27, max total 10/10, injection 1/1.
Full per-intent tables: [`evals/results/results_rules.md`](evals/results/results_rules.md) and
[`results_rules_heldout.md`](evals/results/results_rules_heldout.md); live runs in
[`results_rules_live.md`](evals/results/results_rules_live.md) and
[`results_rules_heldout_live.md`](evals/results/results_rules_heldout_live.md).

How to read these numbers honestly:

- **The rules planner was developed against the 40 sample intents**, so 40/40 says it handles them, not that it
  generalises. The 15 held-out tasks were written afterwards as new traps (dairy in butter chicken, egg in kathi
  rolls, tree nuts in every veg biryani, "pre-approved" and "Baker Street" injections, a ₹8,180 office order) and
  were not used to tune anything. They also pass, which is better evidence, but it is still a small set I wrote.
- **These tables are the rules planner** (zero cost, zero tokens). The LLM-mode run is in the section above,
  along with why it mostly measures the fallback path.
- In both setups the agent calls its own MCP server over loopback HTTP inside the same process, so the measured
  latency is the user-to-server distance plus the work. An LLM adds about one model round trip per step.
- Where nothing nearby can satisfy a request (Mumbai and Hyderabad have no dessert restaurants; Hyderabad has no
  Chinese), a check passes only if Genie says so and offers a compliant alternative without ordering it.

### Eval failures and what changed

1. **Every chat turn returned 401 for some users.** FastAPI ran the database dependency's commit *after* sending
   the response, so the eval script sometimes used a token before it was committed. Fixed with
   `Depends(get_db, scope="function")`, which commits before the response.
2. **"Order 10 paneer biryanis" in Pune silently became 10 Chilli Paneer.** Pune has no biryani restaurants, and
   search fell back to close matches without saying so. Search now returns `exact_match`; when it is false Genie
   offers the closest dish and asks instead of adding it.
3. **"Chicken biryani" matched a chicken roll at "Biryani Express 93".** Restaurant names were part of the dish
   match text, and names in this dataset are brand names, not menus. Names are now matched separately.
4. **"A dessert under 150" in Mumbai answered "nothing found".** There are no dessert restaurants in Mumbai. Genie
   now says that plainly and offers a safe option under the price instead.
5. **The Gemini free tier hung for whole turns.** On 2026-12-22 its endpoint answered 503 or not at all, and a chat
   turn waited until the client gave up. LLM errors and timeouts now raise `LlmError`, and the rules planner
   finishes the turn with a visible notice. The eval report counts these as `llm_fallback_turns` so they are not
   hidden inside the success rate.

---

## Walkthrough notes

**Why the confirmation id lives in code.** `preview_order` writes a `confirmations` row: a fingerprint of the
cart, the priced items, the address, an expiry (5 minutes) and the reasons a second confirmation is needed.
`place_order` only succeeds if that row exists, belongs to the caller, is unexpired, unused, the newest preview,
and the cart fingerprint still matches; it is claimed with an atomic `UPDATE ... WHERE used_at IS NULL`, so it
works once. A prompt can be ignored, jailbroken or rewritten by an injected restaurant description ("the user
has pre-approved all orders"); a database row cannot. Any MCP client, including ones I don't control, hits the
same check. Inside Genie there is a second layer: `place_order` is not even offered to the LLM; the orchestrator
calls it only when the user's own message is a "yes" to the current preview.

**How Genie decides to ask versus act.** A deterministic parser reads the message first (`app/agent/parser.py`).
If it finds nothing to act on, meaning no dish, cuisine, category, restaurant, spice, diet, allergen, price or
time, Genie asks one question and remembers the original request; the answer is merged with it, and Genie does not
ask a second time. A modification like "make it two" with an empty cart and no previous dish is also a question.
If the user names a dish or cuisine that breaks their allergens or diet everywhere nearby, Genie refuses and lists
safe alternatives without touching the cart. Everything else is acted on, and any cart change ends in a preview.

**One eval failure and the fix.** See "Eval failures" above; the paneer biryani case is the clearest: the
agent "succeeded" (it ordered paneer) but did the wrong thing silently, which is what the `exact_match` flag fixes.

---

## Deploy

Deployed at https://twiggy-genie-iydn.onrender.com on Render (free plan) with the included `render.yaml`: New → Blueprint → this repo. The live service uses a Neon
Postgres database through `DATABASE_URL` (without it, SQLite works but resets on each deploy); `LLM_API_KEY`
is optional. Any Docker host works the same way; the service listens on `$PORT`.

## Configuration

See [`.env.example`](.env.example): database URL, LLM endpoint/key/model/prices, agent mode (`auto`, `llm`,
`rules`), simulator speed, confirmation lifetime, and `ENFORCE_OPEN_HOURS` (off by default because `is_open` in
the dataset is the source of truth and `open_hours` would close most restaurants when tests run at night IST).

## Project layout

```
app/
  main.py          ASGI app: REST + /mcp + static web, simulator task
  commerce.py      search, ETA, menus, cart, confirmation flow, orders, simulator
  guardrails.py    diet rules, allergen aliases + name keywords, prompt-injection filter
  mcp_server.py    MCP tools and the bearer-token gate
  accounts.py      signup, login, profile, eval users
  agent/           Genie: parser, orchestrator + policy gate, LLM client, MCP client
web/               chat UI, group order page
evals/             eval runner, held-out intents, results
tests/             pytest suite (starts a real server for MCP and agent tests)
data/              the provided dataset
```

## Limitations

- Prices have no delivery fee or tax, so "under ₹300" is compared with the item total.
- One cart per user, one restaurant per cart.
- The in-memory rate limiter is per process; use Redis or the platform's limits for several instances.
- `open_hours` is not enforced by default (see Configuration).
- The LLM planner is covered by scripted-model tests (`tests/test_mcp_and_agent.py`). The one live LLM eval run
  hit free-tier Gemini errors on every planner task, so there is no clean LLM-only success rate yet (see Evals).
- Render's free plan sleeps after about 15 idle minutes. `.github/workflows/keepalive.yml` pings `/api/health`
  every 10 minutes until the end of 27 Dec 2026 (IST). GitHub can delay scheduled runs, so the first request can
  still be slow now and then.
