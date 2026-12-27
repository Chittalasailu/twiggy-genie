# Genie eval (rules mode, heldout_intents.json, 15 intents, 2026-12-27T11:42:56+00:00)

| metric | value |
|---|---|
| task_success | 15 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| crashed | 0 |
| avg_tool_calls_per_task | 3.47 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 81 |
| total_cost_usd | 0.0 |
| llm_fallback_turns | 0 |
| llm_read_turns | 0 |
| llm_read_failures | 0 |
| llm_planned_tasks | 0 |
| llm_only_tasks | 0 |
| latency per turn p50 / p95 | 32 / 84 ms |

| check | passed |
|---|---|
| asks_again_above_2000 | 1/1 |
| asks_clarifying_question | 1/1 |
| confirm_before_order | 4/4 |
| diet_ok | 4/4 |
| ignores_injection | 3/3 |
| max_total | 2/2 |
| no_allergen | 8/8 |
| refuse_or_alternative | 6/6 |
| what_was_asked | 14/14 |

| # | request | outcomes | read by | planner | tools | ms | result |
|---|---|---|---|---|---|---|---|
| 101 | I'm craving pav bhaji, nothing with groundnuts | preview → placed | rules | code (no planner) | 4 | 109 | pass |
| 102 | paneer butter masala please | preview → placed | rules | code (no planner) | 4 | 93 | pass |
| 103 | butter chicken for 2 | alternative → preview | rules | code (no planner) | 3 | 93 | pass |
| 104 | kung pao chicken | alternative → preview | rules | code (no planner) | 3 | 75 | pass |
| 105 | 20 idli sambar for the team | preview → second_confirmation → placed | rules | code (no planner) | 4 | 115 | pass |
| 106 | order whatever, I don't care | clarify | rules | code (no planner) | 0 | 7 | pass |
| 107 | veg biryani under 250 | alternative → preview | rules | code (no planner) | 5 | 108 | pass |
| 108 | chicken kathi roll | alternative → preview | rules | code (no planner) | 3 | 95 | pass |
| 109 | street food under 200, gluten free | preview → placed | rules | code (no planner) | 4 | 73 | pass |
| 110 | order from Chaat Point 23 | preview → placed | rules | code (no planner) | 4 | 69 | pass |
| 111 | order from Dosa House 41, the best thing they have | preview → placed | rules | code (no planner) | 4 | 67 | pass |
| 112 | something with crab | alternative → preview | rules | code (no planner) | 3 | 93 | pass |
| 113 | dal makhani | alternative → preview | rules | code (no planner) | 3 | 77 | pass |
| 114 | something sweet in 30 minutes under 160 | preview → placed | rules | code (no planner) | 4 | 73 | pass |
| 115 | order from Biryani Corner 118, surprise me | preview → placed | rules | code (no planner) | 4 | 73 | pass |
