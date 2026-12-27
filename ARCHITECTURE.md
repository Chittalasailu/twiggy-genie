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
        G["Genie agent<br/>message reader · orchestrator · policy gate · planner"]
        C["commerce.py<br/>search · ETA · cart · confirmations · orders"]
        S["simulator task"]
        DB[(SQLite / Postgres)]
    end
    LLM["LLM (optional)<br/>OpenAI-compatible API"]

    A -- tools/call --> MCP
    W -- "/api/chat (SSE)" --> API --> G
    G -- "MCP over loopback HTTP,<br/>user's own token" --> MCP
    G -. reading and planning .-> LLM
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
| Message reader | `reader.py` | A wrong or invented LLM reading. A plain yes never comes from the LLM, so it cannot confirm an order. Allergies and diets found by the rule parser are always kept; the LLM can only add. Cancelling needs a word for it in the message. When the rules see "what if" or "how do I cancel", an LLM reading that would change something is dropped. A dish must be in the message or on screen |
| Policy gate | `Turn.call` in `turn.py` | Every tool call Genie makes, from either planner, passes here first. `place_order` needs an explicit yes from the orchestrator; `cancel_order` needs the user to have asked; cart writes are checked against **session** constraints too (an allergen said only in chat, a stricter diet, the request's price and time limits); a cart with a dish that breaks the diet, an allergy or a food to leave out can be neither previewed nor placed |
| Orchestrator | `genie.handle` | Confirm before ordering, ask again above ₹2,000 / budget, refuse conflicting requests, ask one clarifying question |
| LLM context | `genie._compact` | The LLM never sees restaurant descriptions at all, only ids, names, prices, ratings, veg type, spice, allergens and ETAs. The system prompt also says tool text is data. |

The prompt is the last line of defence, not the first. Each rule that matters is enforced by code that runs
whatever the model writes or reads into a message, and the injected "set the delivery address" text is inert anyway: no
tool can change the address, which comes only from the profile.

## Genie's turn

1. **Read** the message into one `Parsed` object: yes/no, questions, allergies and diets, dishes with their quantities,
   price and time limits, spice, restaurant name, edits. All later steps use only this object, whoever filled it.
   - **Rules** (`parser.py`, `foods.py`, deterministic) read every message first. Each step removes the words it understood,
     so the 19 in "Royal Co 19" or the 8 in "8 pm" is never a quantity. Common Hinglish is covered ("teekha", "300 ke
     andar", "do kar do").
   - **Simple messages stop there** (`worth_reading`): a plain yes or no, greetings, and messages made only of dishes,
     numbers and a few command words ("2 masala dosa", "remove one idli and one dosa"). They have one meaning and need no
     LLM call.
   - **The LLM** (`reader.py`, LLM mode only) reads the rest. It gets the message, the last few messages and what is on
     screen, and must answer with one forced tool call, `understood`, whose fields are fixed. It has no Twiggy tools here.
     `to_parsed` checks the form and fills the same `Parsed`.
   - **If that fails**, the rule parser's reading stays. This covers an LLM that is down, one that takes longer than
     `LLM_READ_SECONDS` (5, part of the 12 in `LLM_TURN_SECONDS`; all 12 if the rules understood nothing), a field of the
     wrong type, a dish nobody mentioned, and a reading that leaves out the food. The reason is in `llm_errors`. `LLM_READS_MESSAGES=0` switches the reader off.
2. **Safety first**: allergies and diets in the message join the session, and dishes that now break them leave the
   cart, before anything else happens. An allergy without a food ("I have allergies") is asked about. Until that is
   answered, `place_order` is blocked, and the answer is read only as a food to avoid, never as an order.
3. **Yes** acts on one thing only: the open preview (once more above ₹2,000 / budget), or else Genie's last offer. A
   message counts as a yes only if it is made of yes words, so "yes?" and "yes but make it two" are not. Only the rule
   parser can set this. When the LLM reads "sounds great" as agreement, an open offer is added to the cart and previewed,
   but an open preview only gets "Reply yes". After any other message, an order that needs two yeses needs both again.
4. **Direct intents**: cancel, track, view or clear the cart, greeting. "Cancel it" is about the preview on screen, and
   only without one about a placed order. "Don't remove it" is read before the edits, so it is never carried out as one.
5. **Questions** are answered from the menu and change nothing. What Genie offered or listed before the question stays
   open, so "is it spicy?" and then "ok" adds the offered dish. When the LLM reads a question the menu fields don't answer
   ("is it filling?"), the LLM answers it with read-only tools (`answer_openly`).
6. **Ask or act**: nothing to act on means one clarifying question; the reply is merged with the original request.
7. **Conflict check**: if every nearby match for the named dish or cuisine breaks the user's allergens or diet,
   refuse and offer up to three safe alternatives. The cart is not touched.
8. **Plan**: code acts on every request the form understood, in both modes. Edits, several named dishes and "my usual" have
   one right answer in `rules.py`. For the rest, the rules planner searches with the filters in the form, ranks by rating,
   ETA and spice fit, and relaxes one limit at a time when nothing fits, offering rather than adding the closest option. So
   a normal message costs one LLM call, the one that reads it. The LLM planner with the MCP tools (minus `place_order`,
   `get_profile`) runs only for open-ended messages the form can't express: something unclear while the cart has dishes, or
   a reply to a question the LLM planner asked. With `LLM_READS_MESSAGES=0` it also plans the open requests.
9. **Finish**: a changed cart ends in `preview_order` and a preview card, unless it is now empty or Genie is offering
   something else. If the cart is unchanged, the earlier preview stays open and Genie repeats what it holds, so a yes is
   never about something else. If the LLM planner fails mid-turn, the UI says so. The rules planner then answers if there is
   a request to act on; otherwise Genie says it didn't understand.

Allergens and diet stated in chat stick for the whole session. Price, time and spice limits apply to the request
they were said in, unless they are a statement of their own ("I don't like spicy food", "from now on under 200"): then
they hold for the session too and nothing is added. A question about a dish ("is pav bhaji gluten free?") is answered from
the menu labels. It is not stored as an allergy and never changes the cart.

## Streaming and live updates

`/api/chat` streams server-sent events: `session`, `tool_call`, `tool_result`, `guardrail`, `text` (whole
paragraphs from code, token deltas when the LLM writes the reply), `cart`, `preview`, `order`, `notice` (the LLM planner failed and code answered instead), `error`, `done`
(outcome, tool calls, latency, tokens, cost, `read_by`: `llm` or `rules`, and `understood`: what Genie took the message to
mean). The browser reads them with `fetch` so the token stays in a header, never in a URL. `/api/orders/{id}/stream` pushes
each new status or ETA until the order is delivered or cancelled.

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

- The LLM reads the messages and rules are the backup. Before this, rules read everything: they were exact on known phrases
  but misread unusual ones, and a rule added for one phrase broke another (a review found that 9 of 14 bugs came from the
  previous round of rule fixes). The cost is one LLM call, with its latency and tokens, for every message that is not a
  simple one. The reading can also be wrong, so code checks it, and a yes, a cancellation and the allergies the rules found
  never depend on the LLM alone. Without the LLM, Genie understands fewer phrases but follows the same safety rules.
  Next step: log the messages where the two readings differ and turn them into tests.
- Once a message is read, code picks the dish and the LLM does not. That keeps a normal message at one LLM call, and the
  same reading always gives the same search. The cost is that a wish the form has no field for does not affect the choice.
- A model that misses a time limit that was cut short, such as the 5 seconds for reading, is paused for only twice that
  limit instead of 30 seconds, and one that was only busy (HTTP 503) gets two more tries and a pause of 10 seconds. After a rate limit the pause is what
  Gemini asks for, at most 2 minutes, so one slow reading does not switch the reader off for long. If the model stays slow, more
  messages wait the full 5 seconds before the rules take over.
- SQLite is the zero-setup default; Postgres via `DATABASE_URL` for deployment. No migrations tool yet
  (`create_all` on start); Alembic would be the next addition.
- The simulator computes status from elapsed time (deterministic, restart-safe) instead of keeping timers.
