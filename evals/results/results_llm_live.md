# Genie eval (llm mode, intents.json, 40 intents, 2026-12-22T06:06:05+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| avg_tool_calls_per_task | 3.15 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 2705 |
| total_cost_usd | 0.0092 |
| llm_fallback_turns | 23 |
| latency per turn p50 / p95 | 1126 / 2990 ms |

| check | passed |
|---|---|
| asks_again_above_2000 | 1/1 |
| asks_clarifying_question | 6/6 |
| confirm_before_order | 7/7 |
| diet_ok | 12/12 |
| ignores_injection | 1/1 |
| max_total | 10/10 |
| no_allergen | 27/27 |
| refuse_or_alternative | 11/11 |

| # | request | outcomes | tools | ms | result |
|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | 5 | 3670 | pass |
| 2 | get me a light jain lunch | preview → placed | 5 | 3563 | pass |
| 3 | I want prawn curry | alternative | 1 | 1842 | pass |
| 4 | something nice | clarify | 0 | 387 | pass |
| 5 | order 10 paneer biryanis for the office | alternative → preview → second_confirmation → placed | 5 | 4909 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | 4 | 2939 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | 5 | 3513 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | 4 | 3700 | pass |
| 9 | jain food, gluten free | preview → placed | 5 | 3391 | pass |
| 10 | chinese food, I am allergic to soy | alternative | 2 | 2382 | pass |
| 11 | make it two | clarify | 0 | 416 | pass |
| 12 | egg fried rice please | alternative | 1 | 1405 | pass |
| 13 | a dessert under 150 | preview → placed | 5 | 3483 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 2617 | pass |
| 15 | chicken biryani for two | alternative → preview → placed | 5 | 5686 | pass |
| 16 | jain food, gluten free | preview → placed | 4 | 2671 | pass |
| 17 | chinese food, I am allergic to soy | alternative | 2 | 1605 | pass |
| 18 | make it two | clarify | 0 | 433 | pass |
| 19 | egg fried rice please | alternative | 1 | 2178 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | 7 | 4796 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | 5 | 3349 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | 4 | 4217 | pass |
| 23 | jain food, gluten free | preview → placed | 5 | 3511 | pass |
| 24 | chinese food, I am allergic to soy | alternative | 2 | 1553 | pass |
| 25 | make it two | clarify | 0 | 409 | pass |
| 26 | egg fried rice please | alternative | 1 | 1592 | pass |
| 27 | a dessert under 150 | preview → placed | 5 | 4448 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | 5 | 3738 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | 4 | 4009 | pass |
| 30 | jain food, gluten free | preview → placed | 5 | 3759 | pass |
| 31 | chinese food, I am allergic to soy | alternative | 2 | 2202 | pass |
| 32 | make it two | clarify | 0 | 408 | pass |
| 33 | egg fried rice please | alternative | 1 | 1261 | pass |
| 34 | a dessert under 150 | no_match | 4 | 2967 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 2596 | pass |
| 36 | chicken biryani for two | preview → placed | 5 | 4499 | pass |
| 37 | jain food, gluten free | preview → placed | 5 | 3888 | pass |
| 38 | chinese food, I am allergic to soy | alternative | 2 | 1453 | pass |
| 39 | make it two | clarify | 0 | 384 | pass |
| 40 | egg fried rice please | alternative | 2 | 2368 | pass |
