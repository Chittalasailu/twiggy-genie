# Genie eval (rules mode, intents.json, 40 intents, 2026-12-21T18:15:19+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| avg_tool_calls_per_task | 2.75 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 2384 |
| total_cost_usd | 0.0 |
| latency per turn p50 / p95 | 1345 / 2319 ms |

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
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | 4 | 3615 | pass |
| 2 | get me a light jain lunch | preview → placed | 4 | 2818 | pass |
| 3 | I want prawn curry | alternative | 1 | 1936 | pass |
| 4 | something nice | clarify | 0 | 470 | pass |
| 5 | order 10 paneer biryanis for the office | alternative → preview → second_confirmation → placed | 4 | 4131 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | 4 | 3067 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 3070 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | 4 | 3409 | pass |
| 9 | jain food, gluten free | preview → placed | 4 | 2590 | pass |
| 10 | chinese food, I am allergic to soy | alternative | 2 | 1781 | pass |
| 11 | make it two | clarify | 0 | 373 | pass |
| 12 | egg fried rice please | alternative | 1 | 1930 | pass |
| 13 | a dessert under 150 | preview → placed | 4 | 2675 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 2588 | pass |
| 15 | chicken biryani for two | alternative → preview → placed | 4 | 4176 | pass |
| 16 | jain food, gluten free | preview → placed | 4 | 2711 | pass |
| 17 | chinese food, I am allergic to soy | alternative | 2 | 1609 | pass |
| 18 | make it two | clarify | 0 | 479 | pass |
| 19 | egg fried rice please | alternative | 1 | 1499 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | 6 | 4710 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 2534 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | 4 | 3581 | pass |
| 23 | jain food, gluten free | preview → placed | 4 | 2693 | pass |
| 24 | chinese food, I am allergic to soy | alternative | 2 | 2096 | pass |
| 25 | make it two | clarify | 0 | 511 | pass |
| 26 | egg fried rice please | alternative | 1 | 1345 | pass |
| 27 | a dessert under 150 | preview → placed | 4 | 2664 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 2698 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | 4 | 4841 | pass |
| 30 | jain food, gluten free | preview → placed | 4 | 2573 | pass |
| 31 | chinese food, I am allergic to soy | alternative | 2 | 1857 | pass |
| 32 | make it two | clarify | 0 | 435 | pass |
| 33 | egg fried rice please | alternative | 1 | 1540 | pass |
| 34 | a dessert under 150 | no_match | 3 | 2268 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 2809 | pass |
| 36 | chicken biryani for two | preview → placed | 4 | 3377 | pass |
| 37 | jain food, gluten free | preview → placed | 4 | 3185 | pass |
| 38 | chinese food, I am allergic to soy | alternative | 2 | 2319 | pass |
| 39 | make it two | clarify | 0 | 477 | pass |
| 40 | egg fried rice please | alternative | 2 | 1929 | pass |
