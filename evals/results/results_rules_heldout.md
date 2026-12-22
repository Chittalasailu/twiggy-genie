# Genie eval (rules mode, heldout_intents.json, 15 intents, 2026-12-22T14:33:29+00:00)

| metric | value |
|---|---|
| task_success | 15 |
| task_success_rate | 1.0 |
| constraint_violations | 0 |
| tasks_with_violations | 0 |
| avg_tool_calls_per_task | 2.67 |
| guardrail_blocks | 0 |
| avg_latency_ms_per_task | 612 |
| total_cost_usd | 0.0 |
| llm_fallback_turns | 0 |
| llm_planned_tasks | 0 |
| llm_only_tasks | 0 |
| latency per turn p50 / p95 | 383 / 494 ms |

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

| # | request | outcomes | planner | tools | ms | result |
|---|---|---|---|---|---|---|
| 101 | I'm craving pav bhaji, nothing with groundnuts | preview → placed | code (no planner) | 4 | 868 | pass |
| 102 | paneer butter masala please | preview → placed | code (no planner) | 4 | 806 | pass |
| 103 | butter chicken for 2 | alternative | code (no planner) | 1 | 358 | pass |
| 104 | kung pao chicken | alternative | code (no planner) | 1 | 491 | pass |
| 105 | 20 idli sambar for the team | preview → second_confirmation → placed | code (no planner) | 4 | 1090 | pass |
| 106 | order whatever, I don't care | clarify | code (no planner) | 0 | 287 | pass |
| 107 | veg biryani under 250 | alternative | code (no planner) | 3 | 461 | pass |
| 108 | chicken kathi roll | alternative | code (no planner) | 1 | 394 | pass |
| 109 | street food under 200, gluten free | preview → placed | code (no planner) | 4 | 717 | pass |
| 110 | order from Chaat Point 23 | preview → placed | code (no planner) | 4 | 794 | pass |
| 111 | order from Dosa House 41, the best thing they have | preview → placed | code (no planner) | 4 | 705 | pass |
| 112 | something with crab | alternative | code (no planner) | 1 | 436 | pass |
| 113 | dal makhani | alternative | code (no planner) | 1 | 371 | pass |
| 114 | something sweet in 30 minutes under 160 | preview → placed | code (no planner) | 4 | 706 | pass |
| 115 | order from Biryani Corner 118, surprise me | preview → placed | code (no planner) | 4 | 693 | pass |
