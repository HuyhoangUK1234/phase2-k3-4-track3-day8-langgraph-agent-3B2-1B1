"""Report generation helper."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from .metrics import MetricsReport, ScenarioMetric, evaluate_metrics


def render_report(metrics: MetricsReport) -> str:
    """Render a complete lab report from metrics data."""
    evaluation = evaluate_metrics(metrics)
    scenario_rows = "\n".join(_scenario_row(item) for item in metrics.scenario_metrics)
    check_rows = "\n".join(
        f"| {_escape(check.name)} | {_yes_no(check.passed)} | "
        f"{check.score}/{check.max_score} | {_escape(check.details)} |"
        for check in evaluation.checks
    )
    failed = [item for item in metrics.scenario_metrics if not item.success]
    failure_summary = _failure_summary(failed)
    degraded_summary = _degraded_summary(metrics.scenario_metrics)
    persistence_summary = _persistence_summary(metrics.resume_success)

    return f"""# Day 08 Lab Report

## 1. Team / student

- Name:
- Repo/commit:
- Date: {date.today().isoformat()}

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
| Total scenarios | {metrics.total_scenarios} |
| Success rate | {_percent(metrics.success_rate)} |
| Average nodes visited | {metrics.avg_nodes_visited:.2f} |
| Total retries | {metrics.total_retries} |
| Total approval/HITL events | {metrics.total_interrupts} |
| Resume success | {_yes_no(metrics.resume_success)} |

| Scenario | Expected route | Actual route | Success | Nodes | Retries | Interrupts | Errors |
|---|---|---|---:|---:|---:|---:|---|
{scenario_rows or '| _none_ | _none_ | _none_ | no | 0 | 0 | 0 | _none_ |'}

## 5. Evaluation summary

| Metric | Value |
|---|---:|
| Evaluation score | {evaluation.total_score}/{evaluation.max_score} |
| Evaluation percentage | {_percent(evaluation.percentage)} |

| Check | Passed | Score | Details |
|---|---:|---:|---|
{check_rows}

## 6. Failure analysis

1. Retry or tool failure: error-route scenarios are expected to visit the retry
   node and stop within the configured retry bound. Dead-letter behavior should
   produce a final answer instead of looping forever.
2. Risky action without approval: refund, deletion, cancellation, email-send,
   and other side-effecting requests must pass through `approval` before any
   tool/action path is executed.

Current failed scenarios:

{failure_summary}

Degraded run notes:

{degraded_summary}

## 7. Persistence / recovery evidence

{persistence_summary}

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
"""


def _scenario_row(item: ScenarioMetric) -> str:
    errors = "; ".join(item.errors) if item.errors else "none"
    return (
        f"| {_escape(item.scenario_id)} "
        f"| {_escape(item.expected_route)} "
        f"| {_escape(item.actual_route or 'none')} "
        f"| {_yes_no(item.success)} "
        f"| {item.nodes_visited} "
        f"| {item.retry_count} "
        f"| {item.interrupt_count} "
        f"| {_escape(errors)} |"
    )


def _failure_summary(items: list[ScenarioMetric]) -> str:
    if not items:
        return "- No failed scenarios observed in the latest metrics run."
    return "\n".join(
        f"- `{item.scenario_id}` expected `{item.expected_route}` but got "
        f"`{item.actual_route or 'none'}`."
        for item in items
    )


def _degraded_summary(items: list[ScenarioMetric]) -> str:
    provider_errors = [
        error
        for item in items
        for error in item.errors
        if "llm" in error.lower() or "langchain" in error.lower()
    ]
    if not provider_errors:
        return "- No LLM/provider degradation was recorded in scenario metrics."

    rate_limit_errors = [
        error
        for error in provider_errors
        if "429" in error.lower()
        or "resource_exhausted" in error.lower()
        or "quota exceeded" in error.lower()
    ]
    timeout_errors = [
        error
        for error in provider_errors
        if error not in rate_limit_errors
        and ("timeout" in error.lower() or "timed out" in error.lower())
    ]
    other_count = len(provider_errors) - len(rate_limit_errors) - len(timeout_errors)
    causes = []
    if rate_limit_errors:
        causes.append(f"quota/rate-limit={len(rate_limit_errors)}")
    if timeout_errors:
        causes.append(f"timeout={len(timeout_errors)}")
    if other_count:
        causes.append(f"other-provider={other_count}")

    return (
        f"- Recorded {len(provider_errors)} LLM/provider fallback errors "
        f"({', '.join(causes)}). The graph still completed through fallback paths. "
        "Review provider quota and request timeout before the final grading run."
    )

def _persistence_summary(resume_success: bool) -> str:
    if resume_success:
        return (
            "State-history evidence was observed for every scenario thread. The SQLite "
            "evidence suite also covers on-disk checkpoints, history retrieval, and "
            "crash-resume recovery."
        )
    return (
        "No state-history evidence was recorded in this metrics run. Verify the configured "
        "checkpointer and include a SQLite history or crash-resume run before grading."
    )


def _percent(value: float) -> str:
    return f"{value:.2%}"


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _escape(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def write_report(metrics: MetricsReport, output_path: str | Path) -> None:
    """Write the rendered report to a file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_report(metrics), encoding="utf-8")
