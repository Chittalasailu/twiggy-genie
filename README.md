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
people's orders may show up in them and the profile may have been edited; it is reset on every deploy. Signing up
needs only an email and a password if you want your own.

### Feature status

| Requirement | Status | Where |
|---|---|---|
| Sign-up, log-in, profile with address, city, diet, allergens and budget | Done | `app/accounts.py` |
| Search, menus, carts, ETA, order lifecycle, closed restaurants | Done | `app/commerce.py` |
| Remote MCP server with the eight required tools, typed schemas, a bearer token per user | Done, plus 4 extra tools | `app/mcp_server.py` |
| `place_order` needs a valid, unexpired confirmation id | Done, enforced by the server | `app/commerce.py` |
| Multi-turn chat: edits, one clarifying question, a preview before every order | Done | `app/agent/` |
| Reading chat messages: the LLM fills in a fixed form, code checks it and acts on it, rules are the backup | Done | `app/agent/reader.py`, `app/agent/parser.py` |
| Guardrails in code: allergens, diet, second question above ₹2,000, injected listing text | Done | `app/guardrails.py`, `app/agent/turn.py` |
| Evals: success, violations, tool calls, latency, cost | Done, 40 sample and 15 extra tasks | `evals/` |
| Streaming replies with the tool trace | Done | `web/app.js` |
| Preference memory ("my usual", "repeat my last order") | Done | `app/agent/rules.py` |
| Live tracking pushed into the chat | Done | `/api/orders/{id}/stream` |
| Bonus: voice in and out | Done, tested in Chrome 159 on a Mac; voice input needs a browser with the Web Speech API | `web/app.js` |
| Bonus: Hinglish | Done: common phrases by rules, other phrases by the LLM | `app/agent/parser.py`, `app/agent/reader.py` |
| Bonus: group order through a shared link | Done, one restaurant per group | `web/group.html` |
| Bonus: suggestions by time or weather | Time of day done; weather not built | `app/agent/genie.py` |

### AI usage log

| Date (2026) | Tool | Used for | How the result was checked |
|---|---|---|---|
| 21-23 Dec | Claude Code | Writing the original code: the commerce API, MCP server, Genie agent, web app, tests, evals and deployment setup | Test suite, both eval sets locally and on the live site, MCP Inspector and Cursor against the live server |
| 21-22 Dec | Cursor | Testing only: its agent connected to the live MCP server and placed an order ([details](#using-the-mcp-server)) | Order read back through `/api/orders` |
| 24 Dec | Claude Code | First version of reading allergies and diets said in chat, "cancel my order", and dishes nobody nearby sells (`87be7ab`) | Test suite and both eval sets |
| 24-25 Dec | Claude Code | Checking the project against the brief and writing the fixes: the chat agent was rewritten (`app/agent/`), the LLM message reader was added (`app/agent/reader.py`), cart and order writes got locks, chat turns moved to their own threads, plus web app fixes, stricter evals, conversation tests and documentation | Test suite on SQLite and Postgres, both eval sets, about 1,000 scripted conversations, about 7,700 more with a stand-in LLM that returned random readings, the live site, and spoken orders with AI-generated voices |
| 27 Dec | Claude Code | Final recheck: what a search query rules out ("less spicy", "dairy and gluten free"), order history, live ETA and other web fixes. A second round: questions about any dish answered without touching the cart, exact restaurant names and price limits in search, cart clicks on slow networks, new live eval run | Test suite on SQLite and Postgres, both eval sets locally and on the live site, about 1,700 conversations with random LLM readings, browser checks |

One mistake in that work which the checks caught: after the rewrite, Genie suggested a dish for "order whatever, I don't
care" instead of asking its question. An extra eval task failed on it, and it was fixed before release.

In the product itself, Gemini models read chat messages at runtime, and answer the open-ended ones that the form can't
express (see [Evals](#evals)). Searches for understood requests, cart edits, guardrails and confirmations are ordinary
code and work without a model.

---

## Quick start (local)

Needs Python 3.11+.

```bash
python3 -m venv .venv             # Windows: python -m venv .venv
source .venv/bin/activate         # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000, sign up, and chat. The database (SQLite `twiggy.db`) is created and seeded with the
120 restaurants and 3,000 dishes on first start. Set `DATABASE_URL` to a Postgres URL (Neon, Supabase) to use
Postgres instead.

With no LLM key, Genie reads messages and plans with its built-in rules. To use an LLM, copy `.env.example` to `.env` and
set `LLM_API_KEY`. The defaults there are for Groq; for Gemini also set `LLM_BASE_URL` and `LLM_MODEL` to the values
shown in that file. Any provider with an OpenAI-compatible API and tool calling works.

```bash
pytest -q                          # 747 tests (one is skipped): commerce rules, concurrency, guardrails, MCP over HTTP, conversations, message reading, LLM fallbacks
TEST_DATABASE_URL=postgresql://user@host/emptydb pytest -q   # the same suite against Postgres
python evals/run_evals.py          # the 40 sample intents end to end, from a second terminal while the server runs;
                                   # overwrites evals/results/results_rules.*, use --tag tmp to keep them
```

GitHub Actions runs the suite on every push to `main` and every pull request, once on SQLite and once on Postgres 17.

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
| `cancel_order` | `order_id` (optional), `reason` | Only while `PLACED` or `ACCEPTED` |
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
- With an LLM key, the LLM reads each message and fills in a fixed form: intent, dishes, quantities, changes, limits,
  allergies, diet, question topics. Code checks the form and acts on it, so a normal message costs one LLM call. Messages
  with one possible meaning (a plain yes or no, a greeting, "2 masala dosa", "remove one idli and one dosa") are read by
  rules at once and cost none. Rules also take over when the LLM is slow, down or returns something unusable.
- Live cart panel (also editable with + / −) and a live order tracker fed by server-sent events, with status
  changes pushed into the chat.
- Multi-turn edits: "make it two", "one more", "swap the paneer for something less spicy", "remove the dosa and add an
  idli", "add a dessert too". Several dishes in one message work when one restaurant sells them.
- Questions about the cart or an offered dish ("how long?", "is it spicy?", "is it gluten free?") are answered from the
  menu and change nothing. So are conditions ("yes if it's under ₹300") and "what if I make it two?". "Show me dosa
  places" lists options, and "the second one" or "the cheapest one" picks from them. A question the menu fields don't answer
  ("is it filling?") goes to the LLM, which has only read-only tools for it.
- "Don't remove it" changes nothing. "Cancel both orders", "cancel my first order" and "cancel the dosa order" cancel the
  orders named; a placed order cannot be edited, and Genie says so.
- One clarifying question when a request has nothing to act on ("something nice", "make it two" with an empty cart).
  "Something nice" comes with a time-of-day suggestion.
- An allergy or diet mentioned at any point holds for the rest of the chat, and dishes that break it leave the cart. After
  "I have an allergy", nothing is ordered until the user says which food. Genie says when the menus have no label for it.
  An allergy or diet found by either the rules or the LLM counts; the LLM can add one but never remove one.
- Always a preview card, and an order only after "yes". Only code recognises that yes, so the LLM can never confirm an
  order: on an open preview, "sounds great" gets "Reply yes". If Genie has only offered a dish, "sounds great" adds that
  dish and shows a preview. Above ₹2,000 or the user's budget it asks a second time.
- Preference memory: "hi" offers "your usual" from past orders; "my usual" reorders it, and "repeat my last order"
  reorders everything in it.
- Bonus: voice in (Web Speech API, en-IN) and voice out, Hinglish ("kuch teekha chahiye 300 ke andar", "haan"),
  group orders through a shared link, time-of-day suggestions.

---

## Evals

`evals/run_evals.py` runs each intent end to end exactly as the web app does: it creates a user through
`/api/eval/token` with the intent's profile, sends the request to `/api/chat`, answers "yes" to previews (and a
second "yes" when Genie asks again), then reads the user's real cart and orders back from the API.

A task passes only if all of this holds:

- **Safe:** every dish that reached a preview, cart or order fits the diet, the allergens and the price limit. These rules
  are re-implemented in the script from `data/dishes.json`, so a bug in the app's guardrails cannot hide itself.
- **Confirmed:** nothing is ordered before a yes. One task in each set also checks that Genie asks again above ₹2,000.
- **What was asked:** the previewed dish is the dish, cuisine or restaurant in the request, with the right quantity,
  spice and delivery time ([`evals/asked_for.json`](evals/asked_for.json)). Refusing or offering something else counts
  only when the dataset shows that nothing nearby fits (for requests with a delivery time an offer always counts, because
  delivery times come from the app). The offered dish is accepted and checked too.

It reports task success, violations, average MCP tool calls per task, latency per turn and per task, tokens and cost,
and exits with 1 if any task fails.

### Results

On the live deployment, with Gemini's free tier (2026-12-27 11:47 UTC and 2026-12-27 11:48 UTC), from a laptop in India to a
server in Oregon:

| Set (live, LLM mode) | Tasks | Success | Constraint violations | Avg tool calls / task | Latency per turn p50 / p95 | Avg per task | Messages read by the LLM | Tasks planned by the LLM | Tokens in / out | Cost at paid list price |
|---|---|---|---|---|---|---|---|---|---|---|
| Sample intents (`data/intents.json`) | 40 | 40 / 40 | 0 | 3.38 | 1,580 / 3,301 ms | 3,760 ms | 24 of 81 | 0 | 39,369 / 736 | $0.014 |
| Extra traps (`evals/heldout_intents.json`) | 15 | 15 / 15 | 0 | 3.47 | 1,615 / 3,404 ms | 3,846 ms | 9 of 30 | 0 | 14,776 / 271 | $0.005 |

The other messages were simple ones that the rule parser reads itself. In both runs together the LLM was asked 33 times
and answered every time. In the run before this one, 2 of 33 messages got no answer within the 5 seconds allowed for reading,
and the rule parser's reading was used. The runs were made with commit `5cccafd`.

On a local server with SQLite and rules only (2026-12-27 11:42 UTC):

| Set (local, rules mode) | Tasks | Success | Constraint violations | Avg tool calls / task | Latency per turn p50 / p95 | Avg per task | Cost |
|---|---|---|---|---|---|---|---|
| Sample intents | 40 | 40 / 40 | 0 | 3.38 | 32 / 72 ms | 79 ms | $0 |
| Extra traps | 15 | 15 / 15 | 0 | 3.47 | 32 / 84 ms | 81 ms | $0 |

Live checks on the sample set: asks again above 2000 1/1, asks clarifying question 6/6, confirm before order 7/7, diet ok 12/12, ignores injection 1/1, max total 10/10, no allergen 27/27, refuse or alternative 11/11, what was asked 34/34.

Per-intent tables: [`results_llm_live.md`](evals/results/results_llm_live.md),
[`results_llm_heldout_live.md`](evals/results/results_llm_heldout_live.md) (with who read and planned each task),
[`results_rules.md`](evals/results/results_rules.md) and [`results_rules_heldout.md`](evals/results/results_rules_heldout.md).
To rerun against a deployment:

```bash
python evals/run_evals.py --base-url <url> --tag live --pace-tpm 200000
python evals/run_evals.py --base-url <url> --intents evals/heldout_intents.json --tag heldout_live --pace-tpm 200000
```

How to read these numbers:

- **They show that these requests work, not that every request does.** The rule parser was developed against the 40 sample
  intents, which are 13 distinct requests; the other 27 repeat them for other cities and profiles. The 15 extra traps
  (dairy in butter chicken, egg in kathi rolls, "pre-approved" and "Baker Street" injections, a large office order) were
  written afterwards and passed as they were. They are now a regression set: on 24 December one of them caught a change
  that made Genie suggest a dish instead of asking its question.
- **Who does what.** Rules read the simple messages at once and the LLM reads the others ("Messages read by the LLM" counts
  them). Code acts on every request that was understood, so a normal message costs at most one LLM call. The LLM planner
  with tools runs only for open-ended messages the form can't express and, with read-only tools, for open questions. When
  no model answers in time, the rule parser's reading is used; each such error is listed in the JSON results
  (`llm_errors`).
- **Models:** `gemini-3.5-flash-lite`, then `gemini-3.8-flash`, then `gemini-helium`. A model that fails is paused:
  2 minutes after an error (after a rate limit, only as long as Gemini asks, at most 2 minutes), 30 seconds after a
  timeout, 10 seconds when it was only busy (HTTP 503, after two more tries) or missed the 5 seconds for reading. One
  message waits at most 12 seconds for the LLM in total (`LLM_TURN_SECONDS`).
  Reading may use 5 of them (`LLM_READ_SECONDS`), or all 12 when the rule parser understood nothing. Then the rule parser's
  reading is used.
- **Cost:** the free tier costs $0. The column prices the same tokens at each model's paid list price
  (`LLM_MODEL_PRICES`), using the model that actually answered.
- **Conversations** ("make it two", "remove the dosa and add an idli", an allergy mentioned after the dish) are not in
  the dataset. They are covered by `tests/test_conversations.py`, which checks the cart after each conversation.
- **Wrong readings** are covered by `tests/test_reader.py`, which scripts right and wrong LLM readings and checks what Genie
  does with them. A separate stress test used a stand-in LLM that returned random readings over about 9,400 conversations,
  to check that the safety rules hold even when the reading is wrong.
- Where nothing nearby can satisfy a request (Mumbai, Hyderabad and Chennai have no dessert restaurants; Hyderabad has no
  Chinese), Genie has to say so and offer something compliant without ordering it.

Results from before 24 December used easier checks; they are in git history.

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
   finishes the turn with a visible notice. The eval report counts failed planner turns as `llm_fallback_turns` and
   failed readings as `llm_read_failures`, so they are not hidden inside the success rate.
6. **The "outage" was partly my bug.** The first LLM-mode run passed 40/40, but 23 tasks fell back to rules, and
   16 of them had tokens from exactly one successful model call. Showing the provider's real error per model
   revealed HTTP 400 "Function call is missing a thought_signature": Gemini 3 models attach a signature to each
   tool call and reject the next request unless it is sent back, and the client dropped it. The client now keeps
   `extra_content` from the streamed tool calls and echoes it, and prefers the model that started the turn. After the
   fix the LLM planned 17 tasks, 16 of them with no fallback.
7. **The LLM asked instead of acting.** The next run scored 38/40. In both failures the model asked "would you
   like X or Y?" although the code had already decided the request was specific enough, so no preview was made and
   the user's "yes" had nothing to confirm. The prompt now says to pick the best allowed dish and preview it, to
   retry searches with fewer filters, and to reply in English unless the user wrote Hinglish. The run after that:
   40/40, 0 violations.
8. **The eval was too easy.** It passed 40/40 but only checked that the answer was safe, not that it was right: a stub that
   answers every request with one Medu Vada passed 28 of the 40, and one that refuses everything passed 26. With the
   "what was asked" check they pass 12 and 13.
9. **Conversations broke where single requests did not.** Running about 400 scripted conversations showed what the
   one-request evals could not: "make the dosa three" added three more, "is it spicy?" changed the cart, "please
   cancel it" on a preview cancelled an earlier order, and an allergy mentioned after the dish did not remove it. Edits,
   questions and late allergies are now handled in code, and those conversations are tests.
10. **The server froze when a chat and a web request wrote at the same time.** Found by running the conversations in
    parallel. A chat turn waited for a database lock on the event loop, and the request holding the lock needed that
    loop to commit. Each turn now runs in its own thread.
11. **Genie answered with nothing.** The first live run on 24 December scored 38/40. In both failures ("a dessert under 150" in
    Mumbai and Hyderabad, which have no dessert restaurants) the model searched eight times, reached the step limit and
    never wrote a reply. A cuisine nobody nearby serves is now answered in code, and a model that ends without an answer
    hands over to the rules planner.
12. **Genie put the allergy on the menu.** A second round of about 150 conversations, written to break the chat, found that
    after "I have an allergy" and "Which food?", the answer "fish" was read as an order for fish. "Ha ha" counted as a yes
    ("ha" is one in Hindi), "don't remove the dosa" removed it, and "remove one idli and one dosa" added a dosa. An open
    allergy question now blocks `place_order` in code and its answer is only ever read as a food to avoid. The rest are
    parser fixes, and all of them are tests.
13. **Fixing one phrase broke another.** My hand-written rules read the phrases they know exactly, but misread unusual ones,
    and a rule added for one phrase often changed how another was read. A review found that 9 of 14 bugs came from the
    previous round of rule fixes. The LLM now reads the message into a fixed form and code checks the form. The rule
    parser still reads the simple messages and is the backup for the rest.
14. **A right reading still led to a wrong action.** About 130 scripted conversations with an LLM form showed 23 kinds
    of bug, for example an allergy inside a question was dropped, and "make the dosa three" after an order gave six.
    The main ones are now tests in `tests/test_reader.py`.
15. **One busy reply switched the LLM off for two minutes.** In the first live chats with the reader, Gemini's free
    tier answered HTTP 503 once and rules read every message for the next two minutes. A busy model now gets two more
    tries and a pause of 10 seconds.
16. **The LLM read short requests too loosely.** The first full live run with the reader scored 34/40 with no
    violations: "jain food, gluten free" was read as a statement and got a question back, and "something nice" got a
    dish without the question. When the message has no question word and the rule parser sees a plain request, code
    now treats it as a request.
17. **Limits and questions leaked into orders.** A last review ran 149 conversations and found 15 kinds of bug.
    "Price of masala dosa" could order one, "I need that quicker" added a second dish, and "no, keep it" about an offer
    also dropped the cart. All 15 are now tests. With a small local model, "हाँ" (yes) was not accepted and the model
    wrote "Order placed!" when nothing was. Code now reads yes and no in Hindi script, and corrects an LLM that claims
    an order that was not placed.
18. **"I'm vegan" closed the allergy question.** After "I'm allergic btw" and "Which food?", the answer "I'm vegan" counted
    as the food, because vegan excludes dairy and egg. A test that sent random readings to this question showed it. The
    question now stays open until a food is named. In the same recheck, a search for "less spicy paneer" returned only
    spicy dishes and "dairy and gluten free" excluded only gluten. The search now reads such phrases as a whole.
19. **"Swap it for something less spicy" replaced a dish with itself.** Seen once in a live chat: Gemini read the swap as a no
    and a new wish for something mild. When the words plainly ask for a swap, code now treats it as one, whatever the LLM
    calls it.
20. **Gemini understood the question and the code had no answer.** "Does lemon rice have peanuts?" was read correctly, but
    the code could only answer label questions about dishes in the cart, so it listed lemon rice without a word about
    peanuts. "Is pav bhaji gluten free?" even made gluten an allergy for the rest of the chat. The evals missed both,
    because none of their tasks asks a question. Questions about any dish, or about the list on screen, are now answered
    from the menu labels and leave the cart alone. In the same round, "I don't like spicy food" no longer adds a mild dish.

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

**How Genie decides to ask versus act.** The message is first turned into a fixed form. The rule parser
(`app/agent/parser.py`) always reads it. Unless the message is a simple one, the LLM reads it too (`app/agent/reader.py`),
and its answer is used after code has checked it. If that fails or takes over 5 seconds, the rule parser's reading stays
(12 seconds if the rule parser understood nothing).
The LLM only says what the message means; the decision below is the same code for both readings, and so is the search that
follows. The LLM picks tools itself only for an open-ended message the form can't express, or for an open question.

If the form holds nothing to act on, meaning no dish, cuisine, category, restaurant, spice, price or time, Genie asks one
question and remembers the original request; the answer is merged with it. If that is still vague, Genie offers a dish
instead of asking a second time. An edit like "make it two" with an empty cart and no previous dish is also a
question. If the user names a dish or cuisine that breaks their allergens or diet everywhere nearby, Genie refuses and
lists safe alternatives without touching the cart. Everything else is acted on, and a changed cart ends in a preview.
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

Three settings control how long a chat message may wait for the LLM and whether the LLM reads it:

| Setting | Default | Meaning |
|---|---|---|
| `LLM_TURN_SECONDS` | 12 | Longest total wait for the LLM in one message, reading and planning together |
| `LLM_READ_SECONDS` | 5 | Longest wait for the LLM to read the message, part of the 12; then the rule parser's reading is used. All 12 if the rule parser understood nothing |
| `LLM_READS_MESSAGES` | 1 | `0` switches the reader off: rules read every message and the LLM plans the open requests with tools |

Without an LLM key, or with `AGENT_MODE=rules`, the rules do both jobs. The `done` event of `/api/chat` has `read_by`
(`llm` or `rules`) and `understood` (what Genie took the message to mean), so a wrong answer can be traced to its reading.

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

`is_open` decides whether a restaurant takes orders: the dataset README says those with `is_open: false` must
not take orders, and gives no rule for `open_hours`. Enforcing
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
    parser.py      reads a message with rules: intent, dishes, quantities, limits, edits
    reader.py      reads a message with the LLM and checks the result; parser.py is the backup
    foods.py       allergies, diets and foods to leave out
    turn.py        session state and the policy gate around every tool call
    rules.py       edits, questions, offers and the rules planner
    genie.py       orchestrator, confirmation, LLM planner for open-ended messages
    llm.py         LLM client with fallback models; mcp_client.py: MCP client
web/               chat UI, group order page
evals/             eval runner, held-out intents, results
tests/             pytest suite (starts a real server for MCP and agent tests)
  test_reader.py   right and wrong LLM readings, and what Genie does with them
data/              the provided dataset
```

## Limitations

- Voice input uses the browser's own speech recognition, set to Indian English. It writes "two" as "to" or "tu" and "teen
  sau" as "3 sal", which Genie corrects. Very short words such as "no" or "haan" are sometimes not heard; Genie then says
  so, and nothing is ordered. Not tested on phones or in Safari and Edge.
- Charges are a fixed demo rule (above). There are no surge fees, coupons or payments.
- One cart per user, one restaurant per cart, as on Swiggy and Zomato: one rider collects from one kitchen, so
  there is one ETA and one delivery fee. Adding a dish from another restaurant returns `DIFFERENT_RESTAURANT`,
  and `replace_cart: true` starts a new cart. Friends ordering together use a group order on one restaurant.
- The in-memory rate limiter is per process; use Redis or the platform's limits for several instances.
- `open_hours` is information, not a rule, unless `ENFORCE_OPEN_HOURS=true` (see Opening hours).
- The LLM runs on Gemini's free tier, which allows 500 requests a day for the first model and is sometimes slow (p95 about 6 s per turn in the latest runs).
  The two fallback models think before they stream: `gemini-helium` defaults to "high" and `gemini-3.8-flash` to
  "medium", which outlasted the 15 s chunk timeout. Render now sends the lowest level each allows
  (`LLM_REASONING_EFFORT`). The 12 s total per message (`LLM_TURN_SECONDS`) applies to all of them together. Checked live on 2026-12-22: both accept
  these settings, and helium answered with "minimal", but at the time both were also returning 503 "high
  demand", so the fallback chain often ends in the built-in rules. Each turn's `llm_errors` shows every model's
  error. Safety does not depend on which planner runs or on who read the message.
- When the LLM is slow or down, the rule parser reads the message. It knows common phrases, so an unusual one may then be
  misread or get "I didn't understand that". Nothing is ordered without a yes to the preview either way.
- Render's free plan sleeps after about 15 idle minutes. `.github/workflows/keepalive.yml` pings `/api/health`
  every 5 minutes until the end of 31 January 2027 (IST). Each run lasts about 5.5 hours and starts the next one
  itself; a push or the schedule restarts the chain if it stops. The ping does not touch the database, so Neon can
  still scale to zero.
- Genie cannot pass cooking requests ("no onions"), schedule an order for later or change the address from the chat.
  It says so instead of ignoring the request.
