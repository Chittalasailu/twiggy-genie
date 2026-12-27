# Genie eval (llm mode, intents.json, 40 intents, 2026-12-27T10:30:28+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| crashed | 0 |
| avg_tool_calls_per_task | 3.38 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 4909 |
| total_cost_usd | 0.01254 |
| llm_fallback_turns | 0 |
| llm_read_turns | 22 |
| llm_read_failures | 2 |
| llm_planned_tasks | 0 |
| llm_only_tasks | 0 |
| latency per turn p50 / p95 | 1576 / 6369 ms |
| models that answered (tasks) | gemini-3.5-flash-lite: 22 |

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

| # | request | outcomes | read by | planner | tools | ms | result |
|---|---|---|---|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4978 | pass |
| 2 | get me a light jain lunch | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4723 | pass |
| 3 | I want prawn curry | alternative → preview | rules | code (no planner) | 3 | 3899 | pass |
| 4 | something nice | clarify | gemini-3.5-flash-lite | code (no planner) | 0 | 2548 | pass |
| 5 | order 10 paneer biryanis for the office | alternative → preview → second_confirmation → placed | gemini-3.5-flash-lite | code (no planner) | 5 | 8917 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | rules | code (no planner) | 4 | 8760 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | rules | code (no planner) | 4 | 8515 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | rules | code (no planner) | 4 | 4323 | pass |
| 9 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 5003 | pass |
| 10 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 8254 | pass |
| 11 | make it two | clarify | rules | code (no planner) | 0 | 611 | pass |
| 12 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 3668 | pass |
| 13 | a dessert under 150 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 7907 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 7282 | pass |
| 15 | chicken biryani for two | alternative → preview → placed | rules | code (no planner) | 5 | 6557 | pass |
| 16 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 7124 | pass |
| 17 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 7232 | pass |
| 18 | make it two | clarify | rules | code (no planner) | 0 | 507 | pass |
| 19 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 3654 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | gemini-3.5-flash-lite | code (no planner) | 6 | 5429 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 5736 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | rules | code (no planner) | 4 | 5222 | pass |
| 23 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 7512 | pass |
| 24 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 5629 | pass |
| 25 | make it two | clarify | rules | code (no planner) | 0 | 497 | pass |
| 26 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 3128 | pass |
| 27 | a dessert under 150 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 3959 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4331 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | rules | code (no planner) | 5 | 5716 | pass |
| 30 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4154 | pass |
| 31 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 3971 | pass |
| 32 | make it two | clarify | rules | code (no planner) | 0 | 472 | pass |
| 33 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 3753 | pass |
| 34 | a dessert under 150 | no_match | gemini-3.5-flash-lite | code (no planner) | 3 | 3154 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 5788 | pass |
| 36 | chicken biryani for two | preview → placed | rules | code (no planner) | 4 | 4844 | pass |
| 37 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 6641 | pass |
| 38 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 6593 | pass |
| 39 | make it two | clarify | rules | code (no planner) | 0 | 505 | pass |
| 40 | egg fried rice please | alternative → preview | rules | code (no planner) | 4 | 4872 | pass |
