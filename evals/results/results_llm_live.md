# Genie eval (llm mode, intents.json, 40 intents, 2026-12-27T11:47:11+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| crashed | 0 |
| avg_tool_calls_per_task | 3.38 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 3760 |
| total_cost_usd | 0.01365 |
| llm_fallback_turns | 0 |
| llm_read_turns | 24 |
| llm_read_failures | 0 |
| llm_planned_tasks | 0 |
| llm_only_tasks | 0 |
| latency per turn p50 / p95 | 1580 / 3301 ms |
| models that answered (tasks) | gemini-3.5-flash-lite: 24 |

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
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 6095 | pass |
| 2 | get me a light jain lunch | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4764 | pass |
| 3 | I want prawn curry | alternative → preview | rules | code (no planner) | 3 | 3238 | pass |
| 4 | something nice | clarify | gemini-3.5-flash-lite | code (no planner) | 0 | 1206 | pass |
| 5 | order 10 paneer biryanis for the office | alternative → preview → second_confirmation → placed | gemini-3.5-flash-lite | code (no planner) | 5 | 6931 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 3657 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 3962 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | rules | code (no planner) | 4 | 4367 | pass |
| 9 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4399 | pass |
| 10 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 4209 | pass |
| 11 | make it two | clarify | rules | code (no planner) | 0 | 509 | pass |
| 12 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 2928 | pass |
| 13 | a dessert under 150 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4067 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4102 | pass |
| 15 | chicken biryani for two | alternative → preview → placed | rules | code (no planner) | 5 | 5445 | pass |
| 16 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4427 | pass |
| 17 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 3836 | pass |
| 18 | make it two | clarify | rules | code (no planner) | 0 | 537 | pass |
| 19 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 3864 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | gemini-3.5-flash-lite | code (no planner) | 6 | 5553 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4327 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | rules | code (no planner) | 4 | 4901 | pass |
| 23 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 3979 | pass |
| 24 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 4072 | pass |
| 25 | make it two | clarify | rules | code (no planner) | 0 | 509 | pass |
| 26 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 4309 | pass |
| 27 | a dessert under 150 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 3895 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4042 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | rules | code (no planner) | 5 | 5734 | pass |
| 30 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4548 | pass |
| 31 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 4040 | pass |
| 32 | make it two | clarify | rules | code (no planner) | 0 | 409 | pass |
| 33 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 3195 | pass |
| 34 | a dessert under 150 | no_match | gemini-3.5-flash-lite | code (no planner) | 3 | 2619 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4717 | pass |
| 36 | chicken biryani for two | preview → placed | rules | code (no planner) | 4 | 3892 | pass |
| 37 | jain food, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 4121 | pass |
| 38 | chinese food, I am allergic to soy | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 4 | 4087 | pass |
| 39 | make it two | clarify | rules | code (no planner) | 0 | 514 | pass |
| 40 | egg fried rice please | alternative → preview | rules | code (no planner) | 4 | 4403 | pass |
