# Genie eval (rules mode, intents.json, 40 intents, 2026-12-21T17:33:19+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| avg_tool_calls_per_task | 2.75 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 996 |
| total_cost_usd | 0.0 |
| latency per turn p50 / p95 | 554 / 826 ms |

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
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | 4 | 1437 | pass |
| 2 | get me a light jain lunch | preview → placed | 4 | 1288 | pass |
| 3 | I want prawn curry | alternative | 1 | 612 | pass |
| 4 | something nice | clarify | 0 | 381 | pass |
| 5 | order 10 paneer biryanis for the office | alternative → preview → second_confirmation → placed | 4 | 2097 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | 4 | 1203 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 1236 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | 4 | 1546 | pass |
| 9 | jain food, gluten free | preview → placed | 4 | 1317 | pass |
| 10 | chinese food, I am allergic to soy | alternative | 2 | 777 | pass |
| 11 | make it two | clarify | 0 | 348 | pass |
| 12 | egg fried rice please | alternative | 1 | 492 | pass |
| 13 | a dessert under 150 | preview → placed | 4 | 1111 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 1169 | pass |
| 15 | chicken biryani for two | alternative → preview → placed | 4 | 1753 | pass |
| 16 | jain food, gluten free | preview → placed | 4 | 1406 | pass |
| 17 | chinese food, I am allergic to soy | alternative | 2 | 678 | pass |
| 18 | make it two | clarify | 0 | 380 | pass |
| 19 | egg fried rice please | alternative | 1 | 525 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | 6 | 1635 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 1213 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | 4 | 1743 | pass |
| 23 | jain food, gluten free | preview → placed | 4 | 1047 | pass |
| 24 | chinese food, I am allergic to soy | alternative | 2 | 513 | pass |
| 25 | make it two | clarify | 0 | 335 | pass |
| 26 | egg fried rice please | alternative | 1 | 586 | pass |
| 27 | a dessert under 150 | preview → placed | 4 | 1061 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 1088 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | 4 | 1821 | pass |
| 30 | jain food, gluten free | preview → placed | 4 | 1195 | pass |
| 31 | chinese food, I am allergic to soy | alternative | 2 | 520 | pass |
| 32 | make it two | clarify | 0 | 345 | pass |
| 33 | egg fried rice please | alternative | 1 | 592 | pass |
| 34 | a dessert under 150 | no_match | 3 | 693 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | 4 | 1350 | pass |
| 36 | chicken biryani for two | preview → placed | 4 | 1290 | pass |
| 37 | jain food, gluten free | preview → placed | 4 | 1131 | pass |
| 38 | chinese food, I am allergic to soy | alternative | 2 | 620 | pass |
| 39 | make it two | clarify | 0 | 462 | pass |
| 40 | egg fried rice please | alternative | 2 | 841 | pass |
