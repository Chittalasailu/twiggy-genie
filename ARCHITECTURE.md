# Architecture

## Overview

```mermaid
flowchart LR
    subgraph Clients
        A[Any MCP client<br/>Cursor, MCP Inspector, other assistants]
        W[Genie web app<br/>browser]
    end
    subgraph Service["twiggy-genie (one FastAPI process)"]
        MCP["/mcp<br/>Streamable HTTP + bearer gate"]
        API["/api/*<br/>REST + SSE"]
        G["Genie agent<br/>parser · orchestrator · policy gate · planner"]
        C["commerce.py<br/>search · ETA · cart · confirmations · orders"]
        S["simulator task"]
        DB[(SQLite / Postgres)]
    end
    LLM["LLM (optional)<br/>OpenAI-compatible API"]

    A -- tools/call --> MCP
    W -- "/api/chat (SSE)" --> API --> G
    G -- "MCP over loopback HTTP,<br/>user's own token" --> MCP
    G -. tool calling .-> LLM
    MCP --> C
    API --> C
    C --> DB
    S --> DB
```

Every cart and order change goes through `commerce.py`, whichever door it came in by. The REST API, the MCP tools and
Genie therefore share one set of rules. Genie changes carts and orders only as an MCP client of its own server, with the
signed-in user's token, exactly like an outside assistant; it reads the database directly only for its own checks.

It is one deployable process on purpose: one URL serves the MCP endpoint, the app and the eval contract, and there
is no inter-service auth to get wrong. The pieces are separate modules and could be split later.

## Data model

```mermaid
erDiagram
    users ||--o{ auth_tokens : has
    users ||--o| carts : owns
    carts ||--o{ cart_items : holds
    users ||--o{ confirmations : previews
    users ||--o{ orders : places
    orders ||--o{ order_events : timeline
    orders |o--|| confirmations : "placed with"
    restaurants ||--o{ dishes : serves
    users ||--o{ chat_sessions : chats
    users ||--o{ group_carts : hosts
```

- `users`: email (null for eval users), scrypt password hash, diet, allergens (JSON), budget, city, address, lat/lng.
- `auth_tokens`: only the SHA-256 of each token is stored; tokens expire (30 days, eval tokens 7) and can be revoked.
- `restaurants` / `dishes`: seeded unchanged from the dataset, ids kept (`R001`, `D0001`).
- `carts` / `cart_items`: one cart per user, one restaurant per cart, `version` bumped on every change.
- `confirmations`: the priced cart snapshot behind a confirmation id (see below).
- `orders` / `order_events`: items and address are copied from the confirmation, so later menu or profile
  changes cannot alter a placed order.
- `chat_sessions`: Genie's state per conversation (history, session constraints, pending preview, open offer, last dish).

Per-user isolation: every commerce function takes the acting user and filters by `user_id`. A confirmation or
order id from another user behaves exactly like an unknown id (`INVALID_CONFIRMATION`, `ORDER_NOT_FOUND`), so ids
cannot be probed.

## The confirmation flow

```mermaid
sequenceDiagram
    participant U as User
    participant G as Genie (code)
    participant M as MCP server
    participant C as commerce.py
    U->>G: "chicken biryani for two"
    G->>M: search_restaurants, add_to_cart
    G->>M: preview_order
    M->>C: price cart, store confirmation (fingerprint of cart, address and budget, expiry, reasons)
    C-->>G: confirmation_id, total, requires_second_confirmation
    G-->>U: preview card + "reply yes"
    U->>G: "yes"
    alt above ₹2,000 or budget, first yes
        G-->>U: "are you sure?"
        U->>G: "yes"
    end
    G->>M: place_order(confirmation_id, second_confirmation)
    M->>C: check owner, expiry, unused, newest, cart fingerprint, guardrails
    C-->>G: order PLACED (confirmation claimed atomically)
```

`place_order` refuses with a specific code when the id is missing, unknown, someone else's, expired, superseded
by a newer preview, already used, or when the cart, the address or the budget changed after the preview. Diet, allergens and the open status
are checked again at placement, because a profile or a restaurant can change in those five minutes.

## Concurrency

Assistants call tools in parallel, and the same user can click in the web app while a chat turn runs.

- Every cart write, preview and order placement first takes a lock on the user's row (an update that changes nothing, which works
  on both SQLite and Postgres). Parallel `add_to_cart` calls therefore keep every item, and two dishes from different
  restaurants cannot end up in one cart.
- A confirmation is claimed with `UPDATE ... WHERE used_at IS NULL`, so two parallel `place_order` calls place one order.
- Order status changes (simulator, tracking, cancelling) lock the order the same way, so a tick cannot undo a
  cancellation.
- No database work runs on the server's event loop: tools run in worker threads, and each chat turn runs in a thread of
  its own. A web request needs the event loop to commit and release its lock, so a turn that waited for that lock on
  the loop would stop the whole server.

## Guardrails, in layers

| Layer | Where | What it stops |
|---|---|---|
| Commerce rules | `commerce.py`, `guardrails.py` | Allergen and diet conflicts (declared allergens plus a name keyword net, e.g. "prawn" → shellfish), closed restaurants, other cities, quantities over 20, placing without a valid confirmation, placing above ₹2,000 or budget without `second_confirmation` |
| Listing sanitiser | `guardrails.sanitize_listing_text` | Instruction-like sentences in restaurant text are removed before any client sees them, and the listing is flagged (`description_flagged`). All 8 injected descriptions in the dataset are caught; real text survives. |
| Policy gate | `Turn.call` in `turn.py` | Every tool call Genie makes, from either planner, passes here first. `place_order` needs an explicit yes from the orchestrator; `cancel_order` needs the user to have asked; cart writes are checked against **session** constraints too (an allergen said only in chat, a stricter diet, the request's price and time limits); a cart with a dish that breaks the diet, an allergy or a food to leave out can be neither previewed nor placed |
| Orchestrator | `genie.handle` | Confirm before ordering, ask again above ₹2,000 / budget, refuse conflicting requests, ask one clarifying question |
| LLM context | `genie._compact` | The LLM never sees restaurant descriptions at all, only ids, names, prices, ratings, veg type, spice, allergens and ETAs. The system prompt also says tool text is data. |

The prompt is the last line of defence, not the first. Each rule that matters is enforced by code that runs
whatever the model writes, and the injected "set the delivery address" text is inert anyway: no tool can change
the address, which comes only from the profile.

## Genie's turn

1. **Parse** (`parser.py`, `foods.py`, deterministic): yes/no, questions, allergies and diets, dishes with their
   quantities, price and time limits, spice, restaurant name, edits. Each step removes the words it understood, so the
   19 in "Royal Co 19" or the 8 in "8 pm" is never a quantity. Common Hinglish is covered ("teekha", "300 ke andar",
   "do kar do").
2. **Safety first**: allergies and diets in the message join the session, and dishes that now break them leave the
   cart, before anything else happens. An allergy without a food ("I have allergies") is asked about. Until that is
   answered, `place_order` is blocked, and the answer is read only as a food to avoid, never as an order.
3. **Yes** acts on one thing only: the open preview (once more above ₹2,000 / budget), or else Genie's last offer. A
   message counts as a yes only if it is made of yes words, so "yes?" and "yes but make it two" are not. After any other
   message, an order that needs two yeses needs both again.
4. **Direct intents**: cancel, track, view or clear the cart, greeting. "Cancel it" is about the preview on screen, and
   only without one about a placed order. "Don't remove it" is read before the edits, so it is never carried out as one.
5. **Questions** are answered from the menu and change nothing. What Genie offered or listed before the question stays
   open, so "is it spicy?" and then "ok" adds the offered dish.
6. **Ask or act**: nothing to act on means one clarifying question; the reply is merged with the original request.
7. **Conflict check**: if every nearby match for the named dish or cuisine breaks the user's allergens or diet,
   refuse and offer up to three safe alternatives. The cart is not touched.
8. **Plan**: work with one right answer (edits, several named dishes, "my usual") runs in `rules.py` in both modes, so
   it is exact and needs no model. Open requests go to the LLM with the MCP tools (minus `place_order`,
   `get_profile`) or, without a key, to the rules planner, which searches with the parsed filters, ranks by rating, ETA
   and spice fit, and relaxes one limit at a time when nothing fits, offering rather than adding the closest option.
9. **Finish**: a changed cart ends in `preview_order` and a preview card, unless it is now empty or Genie is offering
   something else. If the cart is unchanged, the earlier
   preview stays open and Genie repeats what it holds, so a yes is never about something else. If the LLM call fails
   mid-turn, the rules planner answers instead and the UI says so.

Allergens and diet stated in chat stick for the whole session. Price, time and spice limits apply to the request
they were said in.

## Streaming and live updates

`/api/chat` streams server-sent events: `session`, `tool_call`, `tool_result`, `guardrail`, `text` (token deltas
in LLM mode), `cart`, `preview`, `order`, `notice` (the LLM failed and the rules planner answered), `error`, `done` (outcome, tool calls, latency, tokens, cost). The browser reads
them with `fetch` so the token stays in a header, never in a URL. `/api/orders/{id}/stream` pushes each status
change until the order is delivered or cancelled.

## MCP transport choices

- Streamable HTTP in **stateless** mode with JSON responses: every request is independent, so it works behind
  load balancers and serverless proxies, and simple test harnesses do not need to manage sessions.
- Auth is checked twice: an ASGI gate returns `401` before the MCP transport runs, and each tool resolves the user
  again from the request's `Authorization` header. There is no ambient "current user" that could leak between
  concurrent requests.
- DNS-rebinding protection from the SDK is disabled because it rejects any non-localhost `Host`; the bearer token
  is the access control.
- The official Python SDK 1.x line (`mcp==1.30.0`) is pinned. It negotiates protocol versions 2024-11-05 through
  2025-11-25 with clients.

## Trade-offs and what I'd do next

- The parser covers ordering language, not all language: a phrase it does not know gets "I didn't understand that" and
  the current cart, or the clarifying question if the cart is empty, never a guess. The alternative, letting the LLM read
  everything, would make yes, allergies and quantities depend on a model that is sometimes unavailable. Next step: log
  the phrases nobody understood and turn them into tests.
- SQLite is the zero-setup default; Postgres via `DATABASE_URL` for deployment. No migrations tool yet
  (`create_all` on start); Alembic would be the next addition.
- The simulator computes status from elapsed time (deterministic, restart-safe) instead of keeping timers.
