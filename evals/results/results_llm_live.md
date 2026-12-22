# Genie eval (llm mode, intents.json, 40 intents, 2026-12-22T10:04:13+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| avg_tool_calls_per_task | 3.3 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 7678 |
| total_cost_usd | 0.09603 |
| llm_fallback_turns | 15 |
| llm_planned_tasks | 11 |
| llm_only_tasks | 8 |
| latency per turn p50 / p95 | 1444 / 29132 ms |
| models that answered (tasks) | gemini-3.5-flash-lite: 8, gemini-helium: 4 |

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

| # | request | outcomes | planner | tools | ms | result |
|---|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | llm (gemini-3.5-flash-lite) | 4 | 4566 | pass |
| 2 | get me a light jain lunch | preview → placed | llm (gemini-3.5-flash-lite) | 7 | 10095 | pass |
| 3 | I want prawn curry | alternative | code (no planner) | 1 | 2003 | pass |
| 4 | something nice | clarify | code (no planner) | 0 | 378 | pass |
| 5 | order 10 paneer biryanis for the office | preview → second_confirmation → placed | llm (gemini-3.5-flash-lite, gemini-helium) | 7 | 50963 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | rules fallback | 8 | 30091 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | rules fallback | 4 | 2959 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | rules fallback | 4 | 3702 | pass |
| 9 | jain food, gluten free | preview → placed | rules fallback | 4 | 3781 | pass |
| 10 | chinese food, I am allergic to soy | alternative | code (no planner) | 2 | 1740 | pass |
| 11 | make it two | clarify | code (no planner) | 0 | 414 | pass |
| 12 | egg fried rice please | alternative | code (no planner) | 1 | 1293 | pass |
| 13 | a dessert under 150 | preview → placed | rules fallback | 4 | 2705 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | llm (gemini-3.5-flash-lite) | 4 | 4913 | pass |
| 15 | chicken biryani for two | preview → placed | llm (gemini-3.5-flash-lite) | 6 | 8375 | pass |
| 16 | jain food, gluten free | preview → placed | llm (gemini-3.5-flash-lite) | 7 | 8982 | pass |
| 17 | chinese food, I am allergic to soy | alternative | code (no planner) | 2 | 2157 | pass |
| 18 | make it two | clarify | code (no planner) | 0 | 489 | pass |
| 19 | egg fried rice please | alternative | code (no planner) | 1 | 2125 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | rules fallback | 11 | 55507 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | llm (gemini-helium) | 4 | 15498 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | llm (gemini-helium) | 4 | 12403 | pass |
| 23 | jain food, gluten free | preview → placed | rules fallback | 4 | 4859 | pass |
| 24 | chinese food, I am allergic to soy | alternative | code (no planner) | 2 | 1824 | pass |
| 25 | make it two | clarify | code (no planner) | 0 | 486 | pass |
| 26 | egg fried rice please | alternative | code (no planner) | 1 | 1949 | pass |
| 27 | a dessert under 150 | preview → placed | rules fallback | 4 | 2873 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | rules fallback | 4 | 2910 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | rules fallback | 4 | 4747 | pass |
| 30 | jain food, gluten free | preview → placed | rules fallback | 4 | 3269 | pass |
| 31 | chinese food, I am allergic to soy | alternative | code (no planner) | 2 | 1726 | pass |
| 32 | make it two | clarify | code (no planner) | 0 | 409 | pass |
| 33 | egg fried rice please | alternative | code (no planner) | 1 | 1444 | pass |
| 34 | a dessert under 150 | no_match | rules fallback | 5 | 11405 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | rules fallback | 4 | 2932 | pass |
| 36 | chicken biryani for two | preview → second_confirmation → placed | rules fallback | 4 | 33790 | pass |
| 37 | jain food, gluten free | preview → placed | rules fallback | 4 | 2866 | pass |
| 38 | chinese food, I am allergic to soy | alternative | code (no planner) | 2 | 2205 | pass |
| 39 | make it two | clarify | code (no planner) | 0 | 534 | pass |
| 40 | egg fried rice please | alternative | code (no planner) | 2 | 1763 | pass |
