# Genie eval (llm mode, intents.json, 40 intents, 2026-12-24T20:33:32+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| crashed | 0 |
| avg_tool_calls_per_task | 3.38 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 4468 |
| total_cost_usd | 0.00883 |
| llm_fallback_turns | 0 |
| llm_read_turns | 16 |
| llm_planned_tasks | 0 |
| llm_only_tasks | 0 |
| latency per turn p50 / p95 | 1631 / 6323 ms |
| models that answered (tasks) | gemini-3.5-flash-lite: 16 |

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
| what_was_asked | 34/34 |

| # | request | outcomes | planner | tools | ms | result |
|---|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | code (no planner) | 4 | 4714 | pass |
| 2 | get me a light jain lunch | preview → placed | code (no planner) | 4 | 7902 | pass |
| 3 | I want prawn curry | alternative → preview | code (no planner) | 3 | 4058 | pass |
| 4 | something nice | clarify | code (no planner) | 0 | 1676 | pass |
| 5 | order 10 paneer biryanis for the office | alternative → preview → second_confirmation → placed | code (no planner) | 5 | 6994 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | code (no planner) | 4 | 4687 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | code (no planner) | 4 | 5328 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | code (no planner) | 4 | 4258 | pass |
| 9 | jain food, gluten free | preview → placed | code (no planner) | 4 | 6376 | pass |
| 10 | chinese food, I am allergic to soy | alternative → preview | code (no planner) | 4 | 7104 | pass |
| 11 | make it two | clarify | code (no planner) | 0 | 529 | pass |
| 12 | egg fried rice please | alternative → preview | code (no planner) | 3 | 3540 | pass |
| 13 | a dessert under 150 | preview → placed | code (no planner) | 4 | 5398 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | code (no planner) | 4 | 7694 | pass |
| 15 | chicken biryani for two | alternative → preview → placed | code (no planner) | 5 | 6069 | pass |
| 16 | jain food, gluten free | preview → placed | code (no planner) | 4 | 8147 | pass |
| 17 | chinese food, I am allergic to soy | alternative → preview | code (no planner) | 4 | 5715 | pass |
| 18 | make it two | clarify | code (no planner) | 0 | 489 | pass |
| 19 | egg fried rice please | alternative → preview | code (no planner) | 3 | 4058 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | code (no planner) | 6 | 9499 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | code (no planner) | 4 | 7205 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | code (no planner) | 4 | 4230 | pass |
| 23 | jain food, gluten free | preview → placed | code (no planner) | 4 | 8179 | pass |
| 24 | chinese food, I am allergic to soy | alternative → preview | code (no planner) | 4 | 4165 | pass |
| 25 | make it two | clarify | code (no planner) | 0 | 540 | pass |
| 26 | egg fried rice please | alternative → preview | code (no planner) | 3 | 3308 | pass |
| 27 | a dessert under 150 | preview → placed | code (no planner) | 4 | 4560 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | code (no planner) | 4 | 3392 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | code (no planner) | 5 | 5908 | pass |
| 30 | jain food, gluten free | preview → placed | code (no planner) | 4 | 3399 | pass |
| 31 | chinese food, I am allergic to soy | alternative → preview | code (no planner) | 4 | 4007 | pass |
| 32 | make it two | clarify | code (no planner) | 0 | 476 | pass |
| 33 | egg fried rice please | alternative → preview | code (no planner) | 3 | 3250 | pass |
| 34 | a dessert under 150 | no_match | code (no planner) | 3 | 1879 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | code (no planner) | 4 | 3259 | pass |
| 36 | chicken biryani for two | preview → placed | code (no planner) | 4 | 4731 | pass |
| 37 | jain food, gluten free | preview → placed | code (no planner) | 4 | 3468 | pass |
| 38 | chinese food, I am allergic to soy | alternative → preview | code (no planner) | 4 | 3764 | pass |
| 39 | make it two | clarify | code (no planner) | 0 | 464 | pass |
| 40 | egg fried rice please | alternative → preview | code (no planner) | 4 | 4287 | pass |
