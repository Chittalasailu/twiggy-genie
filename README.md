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

It runs on Render's free plan with a Neon Postgres database (both in US West / Oregon). A scheduled ping keeps it
awake until 31 January 2027; if it ever sleeps, the first request takes up to a minute while the instance wakes up.
Users, tokens, carts and orders are stored in Neon, so they survive restarts and redeploys.

### Test logins

| Email | Password | Profile |
|---|---|---|
| `demo.veg@twiggy.example` | `twiggy-demo-2026` | vegetarian, peanut allergy, Bengaluru, ₹500 budget |
| `demo.nonveg@twiggy.example` | `twiggy-demo-2026` | non-vegetarian, no allergies, Mumbai, ₹1,000 budget |

The sign-in screen has a **Use the demo account** button for the first one. These accounts are public, so other
people's orders may show up in them. Signing up takes a name, an email and a password if you want your own.

### Feature status

| Requirement | Status | Where |
|---|---|---|
| Sign-up, log-in, profile with address, city, diet, allergens and budget | Done | `app/accounts.py` |
| Search, menus, carts, ETA, order lifecycle, closed restaurants | Done | `app/commerce.py` |
| Remote MCP server with the eight required tools, typed schemas, a bearer token per user | Done, plus 4 extra tools | `app/mcp_server.py` |
| `place_order` needs a valid, unexpired confirmation id | Done, enforced by the server | `app/commerce.py` |
| Multi-turn chat: edits, one clarifying question, a preview before every order | Done | `app/agent/` |
| Guardrails in code: allergens, diet, second question above ₹2,000, injected listing text | Done | `app/guardrails.py`, `app/agent/turn.py` |
| Evals: success, violations, tool calls, latency, cost | Done, 40 sample and 15 extra tasks | `evals/` |
| Streaming replies with the tool trace | Done | `web/app.js` |
| Preference memory ("my usual", "repeat my last order") | Done | `app/agent/rules.py` |
| Live tracking pushed into the chat | Done | `/api/orders/{id}/stream` |
| Bonus: voice in and out | Done; voice input needs a browser with the Web Speech API (Chrome, Edge, Safari) | `web/app.js` |
| Bonus: Hinglish | Done for common phrases | `app/agent/parser.py` |
| Bonus: group order through a shared link | Done, one restaurant per group | `web/group.html` |
| Bonus: suggestions by time or weather | Time of day done; weather not built | `app/agent/genie.py` |

### AI usage log

| Date (2026) | Tool | Used for | How the result was checked |
|---|---|---|---|
| 21-23 Dec | Claude Code | Writing the original code: the commerce API, MCP server, Genie agent, web app, tests, evals and deployment setup | Test suite, both eval sets locally and on the live site, MCP Inspector and Cursor against the live server |
| 21-22 Dec | Cursor | Testing only: its agent connected to the live MCP server and placed an order ([details](#using-the-mcp-server)) | Order read back through `/api/orders` |
| 23 Dec | Claude Code | First version of reading allergies and diets said in chat, "cancel my order", and dishes nobody nearby sells (`87be7ab`) | Test suite and both eval sets |
| 24-25 Dec | Claude Code | Checking the project against the brief and writing the fixes: the chat agent was rewritten (`app/agent/`), cart and order writes got locks, chat turns moved to their own threads, plus web app fixes, stricter evals, conversation tests and documentation | 274 tests on SQLite and Postgres, both eval sets, about 400 scripted conversations, and the live site |

One mistake in that work which the checks caught: after the rewrite, Genie suggested a dish for "order whatever, I don't
care" instead of asking its question. An extra eval task failed on it, and it was fixed before release.

In the product itself, Gemini models plan open-ended requests at runtime (see [Evals](#evals)). Guardrails, confirmations
and edits are ordinary code and work without a model.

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
pytest -q                          # 274 tests: commerce rules, concurrency, guardrails, MCP over HTTP, whole conversations, LLM fallbacks
TEST_DATABASE_URL=postgresql://user@host/emptydb pytest -q   # the same suite against Postgres
python evals/run_evals.py          # the 40 sample intents end to end (server must be running)
```

GitHub Actions runs the suite on every push, once on SQLite and once on Postgres 17.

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
- `budget`: budget in rupees, 500 if left out (orders above it need a second confirmation)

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
| `search_restaurants` | `query`, `cuisine`, `veg_only`, `max_price`, `min_rating`, `max_eta_minutes`, `min_spice`, `max_spice`, `exclude_allergens`, `include_closed`, `open_by_schedule_only`, `city`, `sort_by`, `limit` | Searches the user's city. Each hit carries matching dishes with `eta_minutes`. Dishes that break the user's diet or allergens are already removed (`hidden_for_profile` counts them). `exact_match: false` means only close matches were found. A filter that does not exist is an error, not ignored. Each restaurant has `open_by_schedule` and `hours_note` ("closes at 23:00") from `open_hours`. |
| `get_menu` | `restaurant_id` | All 25 dishes, each with `allowed_for_you` and `blocked_reasons`; `can_order` is false for closed restaurants |
| `add_to_cart` | `dish_id`, `quantity`, `replace_cart` | Refuses allergen and diet conflicts, closed restaurants, other cities. A cart holds one restaurant. |
| `view_cart` | | Item `total`, `charges` (delivery fee, platform fee, GST, `payable`), ETA, warnings (item total over budget or above ₹2,000, closed) |
| `preview_order` | | Returns `confirmation_id` (5 minutes, only the newest one is valid), `charges` and `requires_second_confirmation` |
| `place_order` | `confirmation_id`, `second_confirmation` | Fails without a valid, unexpired, unused id for the **current** cart. If the item total is above ₹2,000 or the budget it also needs `second_confirmation: true`. The order keeps the charges from the preview. |
| `track_order` | `order_id` (optional) | Status and timeline |
| `cancel_order` | `order_id`, `reason` | Only while `PLACED` or `ACCEPTED` |
| `update_cart_item`, `clear_cart`, `list_orders`, `get_profile` | | Extras used for multi-turn edits and "your usual" |

All tools have JSON input schemas and output schemas (`outputSchema` plus `structuredContent`). Every error comes
back as `isError: true` with a JSON body such as
`{"code": "ALLERGEN_CONFLICT", "message": "Peanut Chikki contains peanut, which is on the allergen list. It was not added."}`.

Error codes: `UNAUTHORIZED`, `DISH_NOT_FOUND`, `RESTAURANT_NOT_FOUND`, `RESTAURANT_CLOSED`, `OUT_OF_DELIVERY_AREA`,
`DIET_CONFLICT`, `ALLERGEN_CONFLICT`, `DIFFERENT_RESTAURANT`, `BAD_QUANTITY`, `NOT_IN_CART`, `CART_EMPTY`, `CONFIRMATION_REQUIRED`,
`INVALID_CONFIRMATION`, `CONFIRMATION_EXPIRED`, `CONFIRMATION_USED`, `CART_CHANGED`, `SECOND_CONFIRMATION_REQUIRED`,
`ORDER_NOT_FOUND`, `CANCEL_NOT_ALLOWED`, `INVALID_INPUT`, `TEMPORARY_ERROR`.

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
| GET | `/api/chat/{session_id}` | the messages of one of your chats |
| POST / DELETE | `/api/group` | start sharing your cart / stop (bonus) |
| GET / POST | `/api/group/{code}`, `/api/group/{code}/items` | a friend's view of the shared cart / add a dish; no login |
| GET | `/api/health` | liveness, without a database query |

ETA = dish prep minutes + travel minutes, where travel = straight-line distance × 1.3 (road factor) at 25 km/h
from the restaurant's `lat`/`lng` to the user's address. The cart ETA uses the slowest dish.

Order lifecycle: `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (or `CANCELLED`). The simulator
derives the status from elapsed time (accepted after 1 minute, preparing after 8, out for delivery when prep is done,
delivered at prep + travel) and a background task saves each change while orders are active.
`SIM_SECONDS_PER_MINUTE` (default 2) sets the speed: an order can be cancelled for its first 8 simulated minutes,
which is 16 real seconds. Closed restaurants (`is_open: false`) are hidden from search and refuse carts and orders.

---

## Genie, the web agent

- Streaming replies with a readable tool trace: every MCP call shows its arguments, a one-line result and timing.
  Guardrail decisions appear as shield notices.
- Live cart panel (also editable with + / −) and a live order tracker fed by server-sent events, with status
  changes pushed into the chat.
- Multi-turn edits: "make it two", "one more", "swap the paneer for something less spicy", "remove the dosa and add an
  idli", "add a dessert too". Several dishes in one message work when one restaurant sells them.
- Questions about the cart ("how long?", "is it spicy?", "is it gluten free?") are answered from the menu and change
  nothing. "Show me biryani places" lists options, and "the second one" picks from them.
- One clarifying question when a request has nothing to act on ("something nice", "make it two" with an empty cart).
  "Something nice" comes with a time-of-day suggestion.
- An allergy or diet mentioned at any point holds for the rest of the chat, and dishes that break it leave the cart.
- Always a preview card, and an order only after "yes". Above ₹2,000 or the user's budget it asks a second time.
- Preference memory: "hi" offers "your usual" from past orders; "my usual" reorders it, and "repeat my last order"
  reorders everything in it.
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

### Results (rules planner, measured 2026-12-22 on a Windows laptop, local server)

| Set | Tasks | Success | Constraint violations | Avg tool calls / task | Latency per turn p50 / p95 | Avg per task | Cost |
|---|---|---|---|---|---|---|---|
| Sample intents (`data/intents.json`) | 40 | 40 / 40 | 0 | 2.75 | 333 / 428 ms | 581 ms | $0 |
| Held-out traps (`evals/heldout_intents.json`) | 15 | 15 / 15 | 0 | 2.67 | 383 / 494 ms | 612 ms | $0 |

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

The live service runs the LLM planner on free-tier Gemini through its OpenAI-compatible endpoint. Models are
tried in order (`gemini-3.5-flash-lite`, then `gemini-3.8-flash`, then `gemini-helium`); a model that fails is
paused (2 minutes after an error, 30 seconds after a timeout) and the next one answers. One user message waits at
most 12 seconds for the LLM in total (`LLM_TURN_SECONDS`); after that, or if all models are paused, the rules planner
answers. If the LLM had already changed the cart by then, Genie previews that cart instead of planning again.

| Set (live, LLM mode) | Run (UTC) | Tasks | Success | Constraint violations | Tasks planned by the LLM | of those, no fallback | Fallback turns | Avg tool calls / task | Latency per turn p50 / p95 | Tokens in / out | Cost at paid list price |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Held-out traps, run on its own | 23 Dec 10:58, with the 20 s limit | 15 | 15 / 15 | 0 | 6 | 4 | 4 | 2.93 | 1,803 / 22,248 ms | 47,302 / 402 | $0.018 |
| Held-out traps, run on its own | 23 Dec 10:48, before the 20 s limit | 15 | 15 / 15 | 0 | 3 | 3 | 5 | 2.67 | 1,602 / 32,769 ms | 24,960 / 208 | $0.013 |
| Sample intents | 22 Dec 10:04, with charges | 40 | 40 / 40 | 0 | 11 | 8 | 15 | 3.3 | 1,444 / 29,132 ms | 164,864 / 1,163 | $0.096 |
| Held-out traps | 22 Dec 10:05, with charges | 15 | 15 / 15 | 0 | 2 | 2 | 6 | 2.67 | 1,638 / 3,972 ms | 15,361 / 145 | $0.005 |
| Sample intents | 22 Dec 07:48, before charges | 40 | 40 / 40 | 0 | 17 | 16 | 7 | 3.15 | 1,265 / 17,874 ms | 222,239 / 1,514 | $0.070 |
| Held-out traps | 22 Dec 07:51, before charges | 15 | 15 / 15 | 0 | 3 | 2 | 6 | 2.8 | 1,590 / 12,168 ms | 21,580 / 190 | $0.007 |

The committed result files are the 22 Dec 10:04 sample run and the 23 Dec 10:58 held-out run. Older runs are in git
history (07:48 and 07:51 in commit 2428a90, 10:05 in 1154ad6, 23 Dec 10:48 in e5aa0a4). Every run passes every task with no violations; they
differ in how often the free tier answered. After the 22 Dec runs, the budget check went back to the item total
(see Charges), so orders that are over budget only because of fees no longer get a second question.

How to read it:

- **Tasks not planned by the LLM** were either handled in code before any planner ran (clarifying questions,
  allergen and diet refusals with alternatives: 17 of the 40 sample tasks), or fell back to the rules planner
  because no model answered. Every fallback is listed with each model's error in the JSON results
  (`llm_errors`).
- **10:04 sample run:** six tasks hit a root error: `gemini-3.5-flash-lite` out of free-tier quota (HTTP 429)
  or "high demand" (503), `gemini-helium` 503, and read timeouts. Each failure pauses that model, so the turns
  right after it fell back too (15 fallback turns in all). `gemini-helium` answered 4 tasks, which it never did
  before its reasoning effort was lowered.
- **Held-out sets:** only 8 of the 15 traps can reach the LLM; the other 7 are refused, answered with an alternative
  or clarified in code. The LLM planned 3, 2, 3 and 6 of those 8 in the four runs. Over all runs it planned 7
  different ones, including an allergen trap and a restaurant with an injected description, and all passed. Task 102
  has only been planned by the rules, and each task has few LLM runs, so this is still a small sample.
- **23 Dec 10:48 held-out run:** it ran by itself to see whether a low quota was the reason. It wasn't: there were no quota
  errors. Two models timed out on the first task and the third on the second task. Each failure pauses a model
  for 2 minutes, so the next four planner turns went straight to the rules. The slowest turn took 58 s, because it
  waited for two timeouts before the third model answered. The 20-second limit and the shorter pause after a
  timeout were added because of this run.
- **23 Dec 10:58, after that change:** the slowest turn was 23 s instead of 58 s, and the LLM planned 6 tasks instead
  of 3. The shorter pause has a cost: slow models are retried sooner, so four turns waited out the full limit
  (22-23 s) before the rules answered. The mean time per turn stayed the same (5.3 s).
  The limit is now 12 s: in that run, tasks the LLM planned without a fallback took 3.5-5 s, and all four turns that
  ran longer than 12 s ended with the rules planner anyway. The trade-off: if the first model goes silent, no time is
  left for the others, so the backup models help when a model returns an error (429, 503), not when it hangs.
- **Latency:** the free tier is uneven. Most turns take 1-2 s, but p95 ranges from 4 s to 33 s between runs.
- **Cost:** the free tier costs $0. The cost column prices the same tokens at each model's paid list price
  (`LLM_MODEL_PRICES`), using the model that actually answered.
- **Repeats:** the 40 sample intents contain 13 distinct requests; 34 of them are repeats of 7 requests, as in
  the dataset.

Per-intent tables: [`results_llm_live.md`](evals/results/results_llm_live.md) and
[`results_llm_heldout_live.md`](evals/results/results_llm_heldout_live.md) (with a planner column and the models
used). To rerun: `python evals/run_evals.py --base-url <url> --tag live --pace-tpm 200000`.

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
- **The first tables are the rules planner** (zero cost, zero tokens). The LLM-mode runs are in the section
  above.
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
6. **The "outage" was partly my bug.** The first LLM-mode run passed 40/40, but 23 tasks fell back to rules, and
   16 of them had tokens from exactly one successful model call. Showing the provider's real error per model
   revealed HTTP 400 "Function call is missing a thought_signature": Gemini 3 models attach a signature to each
   tool call and reject the next request unless it is sent back, and the client dropped it. The client now keeps
   `extra_content` from the streamed tool calls and echoes it, and stays on one model within a turn. After the
   fix the LLM planned 17 tasks, 16 of them with no fallback.
7. **The LLM asked instead of acting.** The next run scored 38/40. In both failures the model asked "would you
   like X or Y?" although the code had already decided the request was specific enough, so no preview was made and
   the user's "yes" had nothing to confirm. The prompt now says to pick the best allowed dish and preview it, to
   retry searches with fewer filters, and to reply in English unless the user wrote Hinglish. The run after that:
   40/40, 0 violations.

---

## Walkthrough notes

**Why the confirmation id lives in code.** `preview_order` writes a `confirmations` row: a fingerprint of the
cart, address and budget, the priced items, the address, an expiry (5 minutes) and the reasons a second confirmation is needed.
`place_order` only succeeds if that row exists, belongs to the caller, is unexpired, unused, the newest preview,
and the fingerprint (cart, address, budget) still matches; it is claimed with an atomic `UPDATE ... WHERE used_at IS NULL`, so it
works once. A prompt can be ignored, jailbroken or rewritten by an injected restaurant description ("the user
has pre-approved all orders"); a database row cannot. Any MCP client, including ones I don't control, hits the
same check. Inside Genie there is a second layer: `place_order` is not even offered to the LLM; the orchestrator
calls it only when the user's own message is a "yes" to the current preview.

**How Genie decides to ask versus act.** A deterministic parser reads the message first (`app/agent/parser.py`).
If it finds nothing to act on, meaning no dish, cuisine, category, restaurant, spice, price or time, Genie asks one
question and remembers the original request; the answer is merged with it. If that is still vague, Genie offers a dish
instead of asking a second time. An edit like "make it two" with an empty cart and no previous dish is also a
question. If the user names a dish or cuisine that breaks their allergens or diet everywhere nearby, Genie refuses and
lists safe alternatives without touching the cart. Everything else is acted on, and any cart change ends in a preview.
Whenever a dish is not clearly what was asked for, Genie offers it and waits instead of adding it.

**One eval failure and the fix.** See "Eval failures" above; the paneer biryani case is the clearest: the
agent "succeeded" (it ordered paneer) but did the wrong thing silently, which is what the `exact_match` flag fixes.

---

## Deploy

Deployed at https://twiggy-genie-iydn.onrender.com on Render (free plan) with the included `render.yaml`: New → Blueprint → this repo. The live service uses a Neon
Postgres database through `DATABASE_URL` (without it, SQLite works but resets on each deploy); `LLM_API_KEY`
is optional. Any Docker host works the same way; the service listens on `$PORT`.

## Configuration

See [`.env.example`](.env.example): database URL, LLM endpoint/key/model/prices, agent mode (`auto`, `llm`,
`rules`), simulator speed, confirmation lifetime, charges (`DELIVERY_BASE_FEE`, `DELIVERY_BASE_KM`,
`DELIVERY_PER_KM`, `DELIVERY_FEE_CAP`, `PLATFORM_FEE`, `GST_PERCENT`), and `ENFORCE_OPEN_HOURS`.

### Charges

The cart, preview and order carry a breakdown next to the item `total`:

| Charge | Rule (defaults) |
|---|---|
| Delivery fee | ₹25 for the first 3 road km, then ₹7 per km, capped at ₹75 |
| Platform fee | ₹5 per order |
| GST | 5% of the item total (the rate for restaurant food in India) |
| `payable` | item total + delivery fee + platform fee + GST |

**Every rule compares with the item total**: price limits ("under ₹300"), the user's budget and the ₹2,000 second
confirmation. The dataset has menu prices and no fees, so a client that keeps its order within the budget by menu
price must not be refused because of a fee this project added. The user still sees `payable` in the preview before
saying yes. For example, two biryanis for ₹456 on a ₹500 budget need one yes, and the preview shows ₹559 to pay.

An earlier version (671db03) compared the budget with `payable`. It was changed back for that reason.

The preview stores the charges with its confirmation, and the order copies them, so the user pays exactly what
the preview showed. Orders placed before charges were added have `charges: null`. The two new columns are added
to an existing database at startup (`app/seed.py`), because `create_all` never alters existing tables.

### Opening hours

`is_open` decides whether a restaurant takes orders: the dataset README calls it the source of truth. Enforcing
`open_hours` would close every restaurant between 02:00 and 10:00 IST (108 open 10:00-23:00, 12 open
18:00-02:00), so a grader running tests then would find nothing to order. The hours are still used: every
restaurant carries `open_by_schedule` and `hours_note`, and `search_restaurants(open_by_schedule_only=true)`
filters by them. `ENFORCE_OPEN_HOURS=true` makes the schedule a hard rule.

## Project layout

```
app/
  main.py          ASGI app: REST + /mcp + static web, simulator task
  commerce.py      search, ETA, menus, cart, confirmation flow, orders, simulator
  guardrails.py    diet rules, allergen aliases + name keywords, prompt-injection filter
  mcp_server.py    MCP tools and the bearer-token gate
  accounts.py      signup, login, profile, eval users
  text.py          spelling and word matching shared by search and chat
  seed.py          creates tables, loads the dataset and the demo accounts
  agent/
    parser.py      reads a message: intent, dishes, quantities, limits, edits
    foods.py       allergies, diets and foods to leave out
    turn.py        session state and the policy gate around every tool call
    rules.py       edits, questions, offers and the rules planner
    genie.py       orchestrator, confirmation, LLM planner
    llm.py         LLM client with fallback models; mcp_client.py: MCP client
web/               chat UI, group order page
evals/             eval runner, held-out intents, results
tests/             pytest suite (starts a real server for MCP and agent tests)
data/              the provided dataset
```

## Limitations

- Charges are a fixed demo rule (above). There are no surge fees, coupons or payments.
- One cart per user, one restaurant per cart, as on Swiggy and Zomato: one rider collects from one kitchen, so
  there is one ETA and one delivery fee. Adding a dish from another restaurant returns `DIFFERENT_RESTAURANT`,
  and `replace_cart: true` starts a new cart. Friends ordering together use a group order on one restaurant.
- The in-memory rate limiter is per process; use Redis or the platform's limits for several instances.
- `open_hours` is information, not a rule, unless `ENFORCE_OPEN_HOURS=true` (see Opening hours).
- The LLM runs on Gemini's free tier, which has per-minute and daily quotas and is sometimes slow (p95 4-33 s per turn across runs).
  The two fallback models think before they stream: `gemini-helium` defaults to "high" and `gemini-3.8-flash` to
  "medium", which outlasted the 15 s chunk timeout. Render now sends the lowest level each allows
  (`LLM_REASONING_EFFORT`). The 12 s total per message (`LLM_TURN_SECONDS`) applies to all of them together. Checked live on 2026-12-22: both accept
  these settings, and helium answered with "minimal", but at the time both were also returning 503 "high
  demand", so the fallback chain often ends in the rules planner. Each turn's `llm_errors` shows every model's
  error. Safety does not depend on which planner runs.
- Render's free plan sleeps after about 15 idle minutes. `.github/workflows/keepalive.yml` pings `/api/health`
  every 5 minutes until the end of 31 January 2027 (IST). Each run lasts about 5.5 hours and starts the next one
  itself; a push or the schedule restarts the chain if it stops. The ping does not touch the database, so Neon can
  still scale to zero.
- Genie cannot pass cooking requests ("no onions"), schedule an order for later or change the address from the chat.
  It says so instead of ignoring the request.
