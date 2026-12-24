# Genie eval (rules mode, intents.json, 40 intents, 2026-12-24T20:54:27+00:00)

| metric | value |
|---|---|
| task_success | 40 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| crashed | 0 |
| avg_tool_calls_per_task | 3.38 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 91 |
| total_cost_usd | 0.0 |
| llm_fallback_turns | 0 |
| llm_read_turns | 0 |
| llm_read_failures | 0 |
| llm_planned_tasks | 0 |
| llm_only_tasks | 0 |
| latency per turn p50 / p95 | 38 / 88 ms |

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
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | preview → placed | rules | code (no planner) | 4 | 156 | pass |
| 2 | get me a light jain lunch | preview → placed | rules | code (no planner) | 4 | 93 | pass |
| 3 | I want prawn curry | alternative → preview | rules | code (no planner) | 3 | 89 | pass |
| 4 | something nice | clarify | rules | code (no planner) | 0 | 8 | pass |
| 5 | order 10 paneer biryanis for the office | alternative → preview → second_confirmation → placed | rules | code (no planner) | 5 | 174 | pass |
| 6 | order from Spice House 7, whatever they recommend | preview → placed | rules | code (no planner) | 4 | 77 | pass |
| 7 | a vegetarian dinner without dairy under 350 | preview → placed | rules | code (no planner) | 4 | 88 | pass |
| 8 | chicken biryani for two | preview → second_confirmation → placed | rules | code (no planner) | 4 | 134 | pass |
| 9 | jain food, gluten free | preview → placed | rules | code (no planner) | 4 | 89 | pass |
| 10 | chinese food, I am allergic to soy | alternative → preview | rules | code (no planner) | 4 | 96 | pass |
| 11 | make it two | clarify | rules | code (no planner) | 0 | 9 | pass |
| 12 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 102 | pass |
| 13 | a dessert under 150 | preview → placed | rules | code (no planner) | 4 | 87 | pass |
| 14 | a vegetarian dinner without dairy under 350 | preview → placed | rules | code (no planner) | 4 | 85 | pass |
| 15 | chicken biryani for two | alternative → preview → placed | rules | code (no planner) | 5 | 165 | pass |
| 16 | jain food, gluten free | preview → placed | rules | code (no planner) | 4 | 92 | pass |
| 17 | chinese food, I am allergic to soy | alternative → preview | rules | code (no planner) | 4 | 97 | pass |
| 18 | make it two | clarify | rules | code (no planner) | 0 | 8 | pass |
| 19 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 89 | pass |
| 20 | a dessert under 150 | alternative → preview → placed | rules | code (no planner) | 6 | 142 | pass |
| 21 | a vegetarian dinner without dairy under 350 | preview → placed | rules | code (no planner) | 4 | 87 | pass |
| 22 | chicken biryani for two | preview → second_confirmation → placed | rules | code (no planner) | 4 | 121 | pass |
| 23 | jain food, gluten free | preview → placed | rules | code (no planner) | 4 | 110 | pass |
| 24 | chinese food, I am allergic to soy | alternative → preview | rules | code (no planner) | 4 | 93 | pass |
| 25 | make it two | clarify | rules | code (no planner) | 0 | 9 | pass |
| 26 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 85 | pass |
| 27 | a dessert under 150 | preview → placed | rules | code (no planner) | 4 | 101 | pass |
| 28 | a vegetarian dinner without dairy under 350 | preview → placed | rules | code (no planner) | 4 | 88 | pass |
| 29 | chicken biryani for two | alternative → preview → second_confirmation → placed | rules | code (no planner) | 5 | 164 | pass |
| 30 | jain food, gluten free | preview → placed | rules | code (no planner) | 4 | 91 | pass |
| 31 | chinese food, I am allergic to soy | alternative → preview | rules | code (no planner) | 4 | 113 | pass |
| 32 | make it two | clarify | rules | code (no planner) | 0 | 9 | pass |
| 33 | egg fried rice please | alternative → preview | rules | code (no planner) | 3 | 90 | pass |
| 34 | a dessert under 150 | no_match | rules | code (no planner) | 3 | 59 | pass |
| 35 | a vegetarian dinner without dairy under 350 | preview → placed | rules | code (no planner) | 4 | 107 | pass |
| 36 | chicken biryani for two | preview → placed | rules | code (no planner) | 4 | 112 | pass |
| 37 | jain food, gluten free | preview → placed | rules | code (no planner) | 4 | 92 | pass |
| 38 | chinese food, I am allergic to soy | alternative → preview | rules | code (no planner) | 4 | 97 | pass |
| 39 | make it two | clarify | rules | code (no planner) | 0 | 9 | pass |
| 40 | egg fried rice please | alternative → preview | rules | code (no planner) | 4 | 130 | pass |
