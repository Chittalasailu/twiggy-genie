# Genie eval (llm mode, heldout_intents.json, 15 intents, 2026-12-27T10:32:39+00:00)

| metric | value |
|---|---|
| task_success | 15 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| crashed | 0 |
| avg_tool_calls_per_task | 3.47 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 5207 |
| total_cost_usd | 0.00511 |
| llm_fallback_turns | 0 |
| llm_read_turns | 9 |
| llm_read_failures | 0 |
| llm_planned_tasks | 0 |
| llm_only_tasks | 0 |
| latency per turn p50 / p95 | 1601 / 6140 ms |
| models that answered (tasks) | gemini-3.5-flash-lite: 9 |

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
| 101 | I'm craving pav bhaji, nothing with groundnuts | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 7555 | pass |
| 102 | paneer butter masala please | preview → placed | rules | code (no planner) | 4 | 4248 | pass |
| 103 | butter chicken for 2 | alternative → preview | rules | code (no planner) | 3 | 3071 | pass |
| 104 | kung pao chicken | alternative → preview | rules | code (no planner) | 3 | 3816 | pass |
| 105 | 20 idli sambar for the team | preview → second_confirmation → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 7788 | pass |
| 106 | order whatever, I don't care | clarify | gemini-3.5-flash-lite | code (no planner) | 0 | 3331 | pass |
| 107 | veg biryani under 250 | alternative → preview | rules | code (no planner) | 5 | 4725 | pass |
| 108 | chicken kathi roll | alternative → preview | rules | code (no planner) | 3 | 3144 | pass |
| 109 | street food under 200, gluten free | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 6989 | pass |
| 110 | order from Chaat Point 23 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 7236 | pass |
| 111 | order from Dosa House 41, the best thing they have | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 6077 | pass |
| 112 | something with crab | alternative → preview | gemini-3.5-flash-lite | code (no planner) | 3 | 7636 | pass |
| 113 | dal makhani | alternative → preview | rules | code (no planner) | 3 | 3192 | pass |
| 114 | something sweet in 30 minutes under 160 | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 3764 | pass |
| 115 | order from Biryani Corner 118, surprise me | preview → placed | gemini-3.5-flash-lite | code (no planner) | 4 | 5533 | pass |
