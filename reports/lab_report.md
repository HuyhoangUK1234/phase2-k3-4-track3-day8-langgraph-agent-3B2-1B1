# Day 08 Lab Report

## 1. Team / student

- Name:
- Repo/commit:
- Date: 2026-08-25

## 2. Architecture

The workflow is a LangGraph support-ticket agent with an intake node, LLM-based
classification, conditional routing, tool execution, evaluation, retry handling,
human approval for risky actions, dead-letter fallback, and a final audit node.
All routes terminate through `finalize -> END`, which gives metrics a complete
event trail for every scenario.

Core route design:

| Route | Expected path |
|---|---|
| simple | `intake -> classify -> answer -> finalize` |
| tool | `intake -> classify -> tool -> evaluate -> answer -> finalize` |
| missing_info | `intake -> classify -> clarify -> finalize` |
| risky | `intake -> classify -> risky_action -> approval -> tool -> ... -> finalize` |
| error | `intake -> classify -> retry -> tool -> evaluate`, then answer or dead letter |

## 3. State schema

| Field | Reducer | Why |
|---|---|---|
| `thread_id` | overwrite | Stable identifier for checkpointing and run traceability. |
| `scenario_id` | overwrite | Links runtime state back to scenario metrics. |
| `query` | overwrite | Stores the normalized user request. |
| `route` | overwrite | Stores the current classified route. |
| `risk_level` | overwrite | Captures whether the request needs approval. |
| `attempt` | overwrite | Tracks bounded retry progress. |
| `max_attempts` | overwrite | Defines retry limit for each scenario. |
| `evaluation_result` | overwrite | Gates retry versus answer after tool execution. |
| `pending_question` | overwrite | Stores clarification output for vague requests. |
| `proposed_action` | overwrite | Describes the risky action before approval. |
| `approval` | overwrite | Records the HITL decision. |
| `final_answer` | overwrite | Stores the terminal user-facing response. |
| `messages` | append | Keeps lightweight conversation/debug trace. |
| `tool_results` | append | Preserves each tool attempt for evaluation and audit. |
| `errors` | append | Records retry and failure context. |
| `events` | append | Provides node-level audit data for metrics/reporting. |

## 4. Scenario results

| Metric | Value |
|---|---:|
| Total scenarios | 7 |
| Success rate | 100.00% |
| Average nodes visited | 6.43 |
| Total retries | 3 |
| Total approval/HITL events | 2 |
| Resume success | yes |

| Scenario | Expected route | Actual route | Success | Nodes | Retries | Interrupts | Errors |
|---|---|---|---:|---:|---:|---:|---|
| S01_simple | simple | simple | yes | 4 | 0 | 0 | none |
| S02_tool | tool | tool | yes | 6 | 0 | 0 | none |
| S03_missing | missing_info | missing_info | yes | 4 | 0 | 0 | classify: LLM classification failed (ReadTimeout: The read operation timed out) |
| S04_risky | risky | risky | yes | 8 | 0 | 1 | none |
| S05_error | error | error | yes | 10 | 2 | 0 | attempt 1/3 failed: unsatisfactory result: no tool result yet; attempt 2/3 failed: ERROR: upstream service timed out after 30s (attempt=1, ref=REC-1BD439) |
| S06_delete | risky | risky | yes | 8 | 0 | 1 | none |
| S07_dead_letter | error | error | yes | 5 | 1 | 0 | classify: LLM classification failed (GoogleRateLimitError: Error calling model 'gemini-3.6-flash' (RESOURCE_EXHAUSTED): 429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: https://ai.google.dev/gemini-api/docs/rate-limits. To monitor your current usage, head to: https://ai.dev/rate-limit. \n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 20, model: gemini-3.6-flash\nPlease retry in 3.492898748s.', 'status': 'RESOURCE_EXHAUSTED', 'details': [{'@type': 'type.googleapis.com/google.rpc.Help', 'links': [{'description': 'Learn more about Gemini API quotas', 'url': 'https://ai.google.dev/gemini-api/docs/rate-limits'}]}, {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'quotaMetric': 'generativelanguage.googleapis.com/generate_content_free_tier_requests', 'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier', 'quotaDimensions': {'location': 'global', 'model': 'gemini-3.6-flash'}, 'quotaValue': '20'}]}, {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '3s'}]}}); attempt 1/1 failed: unsatisfactory result: no tool result yet |

## 5. Evaluation summary

| Metric | Value |
|---|---:|
| Evaluation score | 100/100 |
| Evaluation percentage | 100.00% |

| Check | Passed | Score | Details |
|---|---:|---:|---|
| route_accuracy | yes | 30/30 | Actual route matches expected route. Passed 7/7. |
| completion | yes | 20/20 | Each scenario produced a final answer or clarification question. Passed 7/7. |
| approval_path | yes | 15/15 | Risky scenarios recorded an approval/HITL decision. Passed 2/2. |
| retry_coverage | yes | 10/10 | Error scenarios visited the retry node at least once. Passed 2/2. |
| bounded_retry | yes | 10/10 | Retry counts stay within the expected bounded loop. |
| metrics_coverage | yes | 10/10 | Scenario metrics include ids, expected routes, and actual routes. |
| persistence_resume | yes | 5/5 | Resume/state-history evidence is reflected in metrics. |

## 6. Failure analysis

1. Retry or tool failure: error-route scenarios are expected to visit the retry
   node and stop within the configured retry bound. Dead-letter behavior should
   produce a final answer instead of looping forever.
2. Risky action without approval: refund, deletion, cancellation, email-send,
   and other side-effecting requests must pass through `approval` before any
   tool/action path is executed.

Current failed scenarios:

- No failed scenarios observed in the latest metrics run.

Degraded run notes:

- Recorded 2 LLM/provider fallback errors (quota/rate-limit=1, timeout=1). The graph still completed through fallback paths. Review provider quota and request timeout before the final grading run.

## 7. Persistence / recovery evidence

State-history evidence was observed for every scenario thread. The SQLite evidence suite also covers on-disk checkpoints, history retrieval, and crash-resume recovery.

## 8. Extension work

Implemented by the metrics/report owner:

- Deterministic evaluation is generated from `MetricsReport` and written to
  `outputs/evaluation.json`.
- Report rendering is generated directly from `outputs/metrics.json`, keeping
  scenario results, evaluation, and failure analysis synchronized with each run.

Additional extension evidence, such as dashboard screenshots, graph diagrams,
or SQLite resume logs, can be added after a persistence-specific run.

## 9. Improvement plan

If given one more day, the first productionization step would be to make event
latency and node status mandatory in the event schema, then add a richer
observability view that correlates `thread_id`, route, retries, approval, and
final outcome for every run.
