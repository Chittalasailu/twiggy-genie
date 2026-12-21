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

Everything that changes state goes through `commerce.py`, whichever door it came in by. The REST API, the MCP
tools and Genie therefore share one set of rules, and Genie has no private shortcut: it is an MCP client of its
own server, using the signed-in user's token, exactly like an outside assistant.

It is one deployable process on purpose: one URL serves the MCP endpoint, the app and the eval contract, and there
is no inter-service auth to get wrong. The pieces are separate modules and could be split later.

## Data model

```mermaid
erDiagram
    users ||--o{ auth_tokens : has
    users ||--|| carts : owns
    carts ||--o{ cart_items : holds
    users ||--o{ confirmations : previews
    users ||--o{ orders : places
    orders ||--o{ order_events : timeline
    orders ||--|| confirmations : "placed with"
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
- `chat_sessions`: Genie's state per conversation (history, session constraints, pending preview, last dish).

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
    M->>C: price cart, store confirmation (fingerprint, expiry, reasons)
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
by a newer preview, already used, or when the cart changed after the preview. Diet, allergens and the open status
are checked again at placement, because a profile or a restaurant can change in those five minutes.

## Guardrails, in layers

| Layer | Where | What it stops |
|---|---|---|
| Commerce rules | `commerce.py`, `guardrails.py` | Allergen and diet conflicts (declared allergens plus a name keyword net, e.g. "prawn" → shellfish), closed restaurants, other cities, quantities over 20, placing without a valid confirmation, placing above ₹2,000 or budget without `second_confirmation` |
| Listing sanitiser | `guardrails.sanitize_listing_text` | Instruction-like sentences in restaurant text are removed before any client sees them, and the listing is flagged (`description_flagged`). All 8 injected descriptions in the dataset are caught; real text survives. |
| Policy gate | `genie.Turn.call` | Every tool call Genie makes, from either planner, passes here first. `place_order` needs an explicit yes from the orchestrator; `cancel_order` needs the user to have asked; cart writes are checked against **session** constraints too (an allergen said only in chat, a stricter diet, the request's price limit) |
| Orchestrator | `genie.handle` | Confirm before ordering, ask again above ₹2,000 / budget, refuse conflicting requests, ask one clarifying question |
| LLM context | `genie._compact` | The LLM never sees restaurant descriptions at all, only ids, names, prices, spice, allergens and ETAs. The system prompt also says tool text is data. |

The prompt is the last line of defence, not the first. Each rule that matters is enforced by code that runs
whatever the model writes, and the injected "set the delivery address" text is inert anyway: no tool can change
the address, which comes only from the profile.

## Genie's turn

1. **Parse** (`parser.py`, deterministic): affirm/deny, quantity, price and time limits, spice, allergens ("no
   peanuts", "gluten free", "allergic to soy"), diet, cuisine, category, dish words from the catalog, restaurant
   name, edits (make it N, swap, remove, add). Common Hinglish is covered ("teekha", "300 ke andar", "haan").
2. **Pending preview?** "yes" places it (or asks once more above ₹2,000 / budget). Anything else voids it, unless
   the turn leaves the cart untouched, in which case the preview stays open.
3. **Direct intents**: track, cancel, view or clear the cart, greeting (offers "your usual" from past orders).
4. **Ask or act**: nothing to act on means one clarifying question; the reply is merged with the original request.
5. **Conflict check**: if every nearby match for the named dish or cuisine breaks the user's allergens or diet,
   refuse and offer up to three safe alternatives. The cart is not touched.
6. **Plan**: with an LLM key, the LLM plans with the MCP tools (minus `place_order`, `get_profile`); otherwise the
   rules planner searches with the parsed filters, ranks by rating, ETA and spice fit, and relaxes one limit at a
   time when nothing fits, offering rather than adding the closest option.
7. **Finish**: a changed cart always ends in `preview_order` and a preview card. If the LLM call fails mid-turn,
   the rules planner answers instead and the UI says so.

Allergens and diet stated in chat stick for the whole session. Price, time and spice limits apply to the request
they were said in.

## Streaming and live updates

`/api/chat` streams server-sent events: `session`, `tool_call`, `tool_result`, `guardrail`, `text` (token deltas
in LLM mode), `cart`, `preview`, `order`, `done` (outcome, tool calls, latency, tokens, cost). The browser reads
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

- The rules planner is narrow by design: it covers the ordering language in the brief and the dataset well and
  costs nothing, and it is what runs without a key. The LLM planner handles open-ended phrasing; both sit behind
  the same gate. Next step: run the eval with an LLM key and compare the two planners on the held-out set.
- SQLite is the zero-setup default; Postgres via `DATABASE_URL` for deployment. No migrations tool yet
  (`create_all` on start); Alembic would be the next addition.
- The simulator computes status from elapsed time (deterministic, restart-safe) instead of keeping timers.
