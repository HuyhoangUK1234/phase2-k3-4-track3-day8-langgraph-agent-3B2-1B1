"""Metrics schema and helpers."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import mean
from typing import Any

from pydantic import BaseModel, Field


class ScenarioMetric(BaseModel):
    scenario_id: str
    success: bool
    expected_route: str
    actual_route: str | None = None
    nodes_visited: int = 0
    retry_count: int = 0
    interrupt_count: int = 0
    approval_required: bool = False
    approval_observed: bool = False
    latency_ms: int = 0
    errors: list[str] = Field(default_factory=list)


class MetricsReport(BaseModel):
    total_scenarios: int
    success_rate: float
    avg_nodes_visited: float
    total_retries: int
    total_interrupts: int
    resume_success: bool = False
    scenario_metrics: list[ScenarioMetric]


class EvaluationCheck(BaseModel):
    name: str
    passed: bool
    score: int
    max_score: int
    details: str


class EvaluationReport(BaseModel):
    total_score: int
    max_score: int
    percentage: float
    checks: list[EvaluationCheck]
    failure_details: list[str] = Field(default_factory=list)


def metric_from_state(
    state: dict[str, Any],
    expected_route: str,
    approval_required: bool,
) -> ScenarioMetric:
    events = state.get("events", []) or []
    errors = state.get("errors", []) or []
    actual_route = state.get("route")
    approval = state.get("approval")
    nodes = [event.get("node", "unknown") for event in events]
    latency_ms = sum(int(event.get("latency_ms", 0) or 0) for event in events)
    retry_count = sum(1 for node in nodes if node == "retry")
    interrupt_count = sum(1 for node in nodes if node == "approval")
    has_output = bool(state.get("final_answer") or state.get("pending_question"))
    success = actual_route == expected_route and has_output
    if approval_required:
        success = success and approval is not None
    return ScenarioMetric(
        scenario_id=str(state.get("scenario_id", "unknown")),
        success=success,
        expected_route=expected_route,
        actual_route=actual_route,
        nodes_visited=len(nodes),
        retry_count=retry_count,
        interrupt_count=interrupt_count,
        approval_required=approval_required,
        approval_observed=approval is not None,
        latency_ms=latency_ms,
        errors=list(errors),
    )


def summarize_metrics(
    items: list[ScenarioMetric], resume_success: bool = False
) -> MetricsReport:
    if not items:
        raise ValueError("No scenario metrics to summarize")
    return MetricsReport(
        total_scenarios=len(items),
        success_rate=sum(1 for item in items if item.success) / len(items),
        avg_nodes_visited=mean(item.nodes_visited for item in items),
        total_retries=sum(item.retry_count for item in items),
        total_interrupts=sum(item.interrupt_count for item in items),
        resume_success=resume_success,
        scenario_metrics=items,
    )


def evaluate_metrics(report: MetricsReport) -> EvaluationReport:
    """Create a deterministic grading-style evaluation from collected metrics."""
    items = report.scenario_metrics
    failures = [
        f"{item.scenario_id}: expected {item.expected_route}, got {item.actual_route or 'none'}"
        for item in items
        if not item.success
    ]

    route_matches = sum(1 for item in items if item.actual_route == item.expected_route)
    completed = sum(1 for item in items if item.success)
    approval_required = [item for item in items if item.approval_required]
    approval_observed = [item for item in approval_required if item.approval_observed]
    retry_routes = [item for item in items if item.expected_route == "error"]
    retried = [item for item in retry_routes if item.retry_count > 0]
    bounded_retry = all(item.retry_count <= 3 for item in items)
    has_all_required_fields = all(
        item.scenario_id and item.expected_route and item.actual_route is not None
        for item in items
    )

    checks = [
        _fractional_check(
            "route_accuracy",
            route_matches,
            len(items),
            30,
            "Actual route matches expected route.",
        ),
        _fractional_check(
            "completion",
            completed,
            len(items),
            20,
            "Each scenario produced a final answer or clarification question.",
        ),
        _fractional_check(
            "approval_path",
            len(approval_observed),
            len(approval_required),
            15,
            "Risky scenarios recorded an approval/HITL decision.",
        ),
        _fractional_check(
            "retry_coverage",
            len(retried),
            len(retry_routes),
            10,
            "Error scenarios visited the retry node at least once.",
        ),
        EvaluationCheck(
            name="bounded_retry",
            passed=bounded_retry,
            score=10 if bounded_retry else 0,
            max_score=10,
            details="Retry counts stay within the expected bounded loop.",
        ),
        EvaluationCheck(
            name="metrics_coverage",
            passed=has_all_required_fields,
            score=10 if has_all_required_fields else 0,
            max_score=10,
            details="Scenario metrics include ids, expected routes, and actual routes.",
        ),
        EvaluationCheck(
            name="persistence_resume",
            passed=report.resume_success,
            score=5 if report.resume_success else 0,
            max_score=5,
            details="Resume/state-history evidence is reflected in metrics.",
        ),
    ]
    total_score = sum(check.score for check in checks)
    max_score = sum(check.max_score for check in checks)
    return EvaluationReport(
        total_score=total_score,
        max_score=max_score,
        percentage=total_score / max_score if max_score else 0.0,
        checks=checks,
        failure_details=failures,
    )


def _fractional_check(
    name: str,
    passed_count: int,
    total_count: int,
    max_score: int,
    details: str,
) -> EvaluationCheck:
    if total_count == 0:
        return EvaluationCheck(
            name=name,
            passed=True,
            score=max_score,
            max_score=max_score,
            details=f"{details} No applicable scenarios.",
        )
    score = round(max_score * passed_count / total_count)
    return EvaluationCheck(
        name=name,
        passed=passed_count == total_count,
        score=score,
        max_score=max_score,
        details=f"{details} Passed {passed_count}/{total_count}.",
    )


def write_metrics(report: MetricsReport, output_path: str | Path) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")


def write_evaluation(report: EvaluationReport, output_path: str | Path) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")
