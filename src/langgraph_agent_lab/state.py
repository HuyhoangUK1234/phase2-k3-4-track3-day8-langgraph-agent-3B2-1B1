"""State schema for the Day 08 LangGraph lab.

Reducer policy (the contract every node must respect):

* Append-only (``Annotated[list[...], add]``) -- the audit trail. Two nodes may write in the
  same superstep and both writes must survive: ``messages``, ``tool_results``, ``errors``,
  ``events``.
* Overwrite (plain annotation) -- the "current status" of the run. A later write must replace
  the earlier one, otherwise routing would read a stale value: ``route``, ``risk_level``,
  ``attempt``, ``final_answer``, ``evaluation_result``, ``pending_question``,
  ``proposed_action``, ``approval``.

Everything stored here must stay JSON-serializable so the checkpointer can persist it.
"""

from __future__ import annotations

from enum import StrEnum
from operator import add
from typing import Annotated, Any, TypedDict

from pydantic import BaseModel, Field, field_validator


class Route(StrEnum):
    SIMPLE = "simple"
    TOOL = "tool"
    MISSING_INFO = "missing_info"
    RISKY = "risky"
    ERROR = "error"
    DEAD_LETTER = "dead_letter"
    DONE = "done"


class LabEvent(BaseModel):
    """Append-only audit event for grading and debugging."""

    node: str
    event_type: str
    message: str
    latency_ms: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecision(BaseModel):
    approved: bool = False
    reviewer: str = "mock-reviewer"
    comment: str = ""


class AgentState(TypedDict, total=False):
    """LangGraph state.

    See the module docstring for the append-only vs overwrite policy.
    """

    # --- identity / input (written once by initial_state) ---
    thread_id: str
    scenario_id: str
    query: str

    # --- overwrite: current status, read by the routing functions ---
    route: str
    risk_level: str
    attempt: int
    max_attempts: int
    final_answer: str | None
    evaluation_result: str  # "success" | "needs_retry", drives route_after_evaluate
    pending_question: str | None  # clarification question asked back to the user
    proposed_action: str | None  # risky action waiting for human sign-off
    approval: dict[str, Any] | None  # ApprovalDecision dump, drives route_after_approval

    # --- append-only: audit trail ---
    messages: Annotated[list[str], add]
    tool_results: Annotated[list[str], add]
    errors: Annotated[list[str], add]
    events: Annotated[list[dict[str, Any]], add]


class Scenario(BaseModel):
    id: str
    query: str
    expected_route: Route
    requires_approval: bool = False
    should_retry: bool = False
    max_attempts: int = 3
    tags: list[str] = Field(default_factory=list)

    @field_validator("query")
    @classmethod
    def query_must_not_be_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be empty")
        return value


def initial_state(scenario: Scenario) -> AgentState:
    """Create a serializable initial state for one scenario."""
    return {
        "thread_id": f"thread-{scenario.id}",
        "scenario_id": scenario.id,
        "query": scenario.query,
        "route": "",
        "risk_level": "unknown",
        "attempt": 0,
        "max_attempts": scenario.max_attempts,
        "final_answer": None,
        "evaluation_result": "",
        "pending_question": None,
        "proposed_action": None,
        "approval": None,
        "messages": [],
        "tool_results": [],
        "errors": [],
        "events": [],
    }


def make_event(
    node: str,
    event_type: str,
    message: str,
    latency_ms: int = 0,
    **metadata: Any,  # noqa: ANN401
) -> dict[str, Any]:
    """Create a normalized event payload.

    ``node`` must match the node name registered in graph.py -- metrics.py counts retries and
    approvals by looking at this exact string.
    """
    return LabEvent(
        node=node,
        event_type=event_type,
        message=message,
        latency_ms=latency_ms,
        metadata=metadata,
    ).model_dump()
