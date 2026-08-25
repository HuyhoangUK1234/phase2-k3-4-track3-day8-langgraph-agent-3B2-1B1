"""Node functions for the LangGraph workflow.

Each function receives AgentState and returns a partial state update dict.
Do NOT mutate input state — return new values only.

LLM REQUIREMENT:
- classify_node MUST use a real LLM call (structured output for intent classification)
- answer_node MUST use a real LLM call (grounded response generation)
- evaluate_node SHOULD use LLM-as-judge (bonus points; heuristic acceptable for base score)

The ``node`` string passed to make_event MUST match the node name registered in graph.py:
intake, classify, tool, evaluate, answer, clarify, risky_action, approval, retry,
dead_letter, finalize. metrics.py counts retries and approvals from those strings.
"""

from __future__ import annotations

import hashlib
import os
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from .llm import get_llm
from .state import AgentState, ApprovalDecision, Route, make_event

# Number of leading attempts a flaky tool is allowed to fail on the "error" route. Attempt 0 and
# attempt 1 fail, attempt 2 succeeds -- enough to exercise the retry loop without hanging on it.
FLAKY_ATTEMPTS = 2

# Provider rate-limit backoff (free-tier keys hit per-minute quotas easily).
LLM_MAX_RETRIES = 2
LLM_RETRY_BASE_SECONDS = 10.0

RouteLiteral = Literal["simple", "tool", "missing_info", "risky", "error"]


# ─── LLM output schemas ──────────────────────────────────────────────
class Classification(BaseModel):
    """Structured output contract for classify_node."""

    route: RouteLiteral = Field(description="The single best route for this message.")
    reason: str = Field(default="", description="One short sentence justifying the route.")


class Judgement(BaseModel):
    """Structured output contract for the optional LLM-as-judge in evaluate_node."""

    sufficient: bool = Field(description="True if the tool result answers the user's request.")
    reason: str = Field(default="", description="One short sentence justifying the verdict.")


CLASSIFY_SYSTEM_PROMPT = """You are the intent router of a customer-support agent.
Classify the user's message into exactly ONE route.

Check the routes in this priority order and pick the FIRST one that matches:

1. risky - the message asks the agent to perform an action with real-world side effects that
   are hard to undo: moving money, deleting or wiping records or accounts, sending messages to
   customers, changing permissions. Example: "wipe the staging database".
2. tool - the message needs a lookup or a computation against an internal system before it can
   be answered, but nothing destructive. Example: "what is the shipping status of ticket 88?".
3. missing_info - the message is a request the agent cannot act on because it names no object,
   no identifier and no context, AND it does not report a system fault.
   Example: "it is broken, help me".
4. error - the message REPORTS a system fault the agent has to recover from: a crash, timeout,
   exception, unavailable service or a failed attempt. Choose this even when the message is
   vague about which system, when it happened, or what was being processed.
   Example: "the sync job threw a connection reset", "processing keeps failing".
5. simple - anything else: a general how-to question answerable from general knowledge.
   Example: "where do I change my notification settings?".

Tie-breaks:
- A message that both requests a destructive action and mentions a failure is still risky.
- A vague message that mentions a failure, timeout, crash or an inability to recover is
  error, never missing_info: the failure itself is the thing to act on."""

ANSWER_SYSTEM_PROMPT = """You are a customer-support agent writing the final reply.

Rules:
- Ground every claim in the CONTEXT block. Never invent order numbers, dates or amounts.
- If a tool result is present, quote the concrete values it contains.
- If an action was executed after human approval, say so explicitly.
- If the context is thin, say what you can confirm and what you still need.
- 2 to 4 sentences, plain text, no markdown, no bullet points."""

CLARIFY_SYSTEM_PROMPT = """You are a customer-support agent. The request cannot be acted on yet.

Write exactly ONE short question that unblocks the request: name the specific missing detail
(identifier, account, product, desired outcome). Do not apologise, do not add anything else,
do not guess what the user meant."""

JUDGE_SYSTEM_PROMPT = """You judge whether a tool result is good enough to answer a user.

Answer sufficient=false only if the result is empty, is an error, or clearly does not address
the request. A terse but relevant result is sufficient."""


# ─── helpers ─────────────────────────────────────────────────────────
def _elapsed_ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _flag(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _record_id(query: str) -> str:
    """Stable pseudo-record id so mock tool output is reproducible across runs."""
    return "REC-" + hashlib.sha1(query.encode("utf-8")).hexdigest()[:6].upper()


def _fallback_route(query: str) -> str:
    """Keyword fallback used ONLY when the LLM call fails, so a run never dies on a 429.

    The real classifier is the LLM in classify_node; this only keeps the graph observable
    when the provider is unreachable.
    """
    text = query.lower()
    risky = ("refund", "delete", "remove", "wipe", "transfer", "send confirmation", "send email")
    tool = ("lookup", "look up", "status", "check", "find", "search", "order", "ticket")
    error = ("timeout", "failure", "failed", "crash", "exception", "cannot recover", "error")
    if any(word in text for word in risky):
        return Route.RISKY.value
    if any(word in text for word in tool):
        return Route.TOOL.value
    if any(word in text for word in error):
        return Route.ERROR.value
    if len(text.split()) <= 4:
        return Route.MISSING_INFO.value
    return Route.SIMPLE.value


def _approval_view(state: AgentState) -> tuple[bool, str]:
    """Return (approved, human readable summary) for the current approval decision."""
    approval = state.get("approval")
    if not isinstance(approval, dict):
        return False, "no approval requested"
    approved = bool(approval.get("approved"))
    verdict = "APPROVED" if approved else "REJECTED"
    reviewer = approval.get("reviewer", "unknown")
    comment = approval.get("comment", "")
    suffix = f" ({comment})" if comment else ""
    return approved, f"{verdict} by {reviewer}{suffix}"


def _build_context(state: AgentState) -> str:
    """Collect everything the answer LLM is allowed to ground its reply in."""
    lines = [f"User request: {state.get('query', '')}"]
    tool_results = state.get("tool_results") or []
    if tool_results:
        lines.append("Tool results (most recent last):")
        lines.extend(f"  - {item}" for item in tool_results[-3:])
    else:
        lines.append("Tool results: none (answer from general knowledge)")
    if state.get("proposed_action"):
        approved, summary = _approval_view(state)
        lines.append(f"Proposed action: {state['proposed_action']}")
        lines.append(f"Human review: {summary} (executed={approved})")
    errors = state.get("errors") or []
    if errors:
        lines.append(f"Recovered failures: {len(errors)} (the request eventually succeeded)")
    return "\n".join(lines)


def _is_rate_limit(exc: Exception) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    return "429" in text or "resource_exhausted" in text or "rate limit" in text


def _invoke_llm(runnable: Any, messages: list[tuple[str, str]]) -> Any:  # noqa: ANN401
    """Invoke a chat model, backing off on provider rate limits.

    Free-tier keys hit per-minute quotas easily; without this a single 429 would silently
    downgrade a node to its fallback and make the metrics look worse than the code is.
    """
    last_exc: Exception | None = None
    for attempt in range(LLM_MAX_RETRIES + 1):
        try:
            return runnable.invoke(messages)
        except Exception as exc:  # noqa: BLE001 - re-raised below unless it is a rate limit
            last_exc = exc
            if attempt == LLM_MAX_RETRIES or not _is_rate_limit(exc):
                raise
            time.sleep(LLM_RETRY_BASE_SECONDS * (attempt + 1))
    raise last_exc if last_exc else RuntimeError("LLM invocation failed")


def _text_of(response: Any) -> str:  # noqa: ANN401
    """Flatten a chat response into plain text across providers."""
    content = getattr(response, "content", response)
    if isinstance(content, list):  # some providers return a list of content blocks
        parts = [
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        ]
        content = " ".join(part for part in parts if part)
    return str(content).strip()


# ─── EXAMPLE: working node (provided for reference) ──────────────────
def intake_node(state: AgentState) -> dict:
    """Normalize raw query. This node is provided as a working example."""
    query = state.get("query", "").strip()
    return {
        "query": query,
        "messages": [f"intake:{query[:40]}"],
        "events": [make_event("intake", "completed", "query normalized")],
    }


# ─── nodes ───────────────────────────────────────────────────────────
def classify_node(state: AgentState) -> dict[str, Any]:
    """Classify the query into a route with an LLM structured-output call.

    Writes the route string that route_after_classify reads, plus a risk_level derived from it.
    """
    start = time.perf_counter()
    query = state.get("query", "")
    errors: list[str] = []
    route: str
    reason: str

    try:
        classifier = get_llm().with_structured_output(Classification)
        raw = _invoke_llm(
            classifier,
            [
                ("system", CLASSIFY_SYSTEM_PROMPT),
                ("human", f"Message from the user:\n{query}"),
            ],
        )
        parsed = raw if isinstance(raw, Classification) else Classification.model_validate(raw)
        route = parsed.route
        reason = parsed.reason
        source = "llm"
    except Exception as exc:  # noqa: BLE001 - a classifier outage must not kill the run
        route = _fallback_route(query)
        reason = f"LLM classification failed ({type(exc).__name__}: {exc})"
        source = "keyword_fallback"
        errors.append(f"classify: {reason}")

    risk_level = "high" if route == Route.RISKY.value else "low"
    update: dict[str, Any] = {
        "route": route,
        "risk_level": risk_level,
        "messages": [f"classify:{route}"],
        "events": [
            make_event(
                "classify",
                "completed",
                f"route={route} risk={risk_level}",
                latency_ms=_elapsed_ms(start),
                source=source,
                reason=reason,
            )
        ],
    }
    if errors:
        update["errors"] = errors
    return update


def tool_node(state: AgentState) -> dict[str, Any]:
    """Execute a mock tool call, with a transient failure on the error route.

    The first FLAKY_ATTEMPTS attempts of an "error" scenario return a string containing
    "ERROR", which evaluate_node turns into a retry.
    """
    start = time.perf_counter()
    route = state.get("route", "")
    attempt = int(state.get("attempt", 0))
    query = state.get("query", "")
    approved, approval_summary = _approval_view(state)

    if route == Route.ERROR.value and attempt < FLAKY_ATTEMPTS:
        result = (
            f"ERROR: upstream service timed out after 30s "
            f"(attempt={attempt}, ref={_record_id(query)})"
        )
        event_type = "failed"
        message = f"tool failed transiently on attempt {attempt}"
    elif state.get("proposed_action") and approved:
        result = (
            f"TOOL_OK: executed approved action id={_record_id(query)} "
            f"status=completed review={approval_summary}"
        )
        event_type = "completed"
        message = "approved risky action executed"
    else:
        snippet = query[:60]
        result = (
            f"TOOL_OK: record={_record_id(query)} status=found "
            f"summary=lookup for '{snippet}' returned 1 matching record"
        )
        event_type = "completed"
        message = "mock lookup succeeded"

    return {
        "tool_results": [result],
        "messages": [f"tool:{event_type}"],
        "events": [
            make_event(
                "tool",
                event_type,
                message,
                latency_ms=_elapsed_ms(start),
                attempt=attempt,
                route=route,
            )
        ],
    }


def evaluate_node(state: AgentState) -> dict[str, Any]:
    """Evaluate the latest tool result — the retry-loop gate.

    Heuristic by default so metrics stay deterministic. Set LLM_JUDGE=true to add the
    LLM-as-judge pass; it can only downgrade a heuristic "success", and only while retries
    remain, so the loop stays bounded.
    """
    start = time.perf_counter()
    tool_results = state.get("tool_results") or []
    latest = tool_results[-1] if tool_results else ""
    attempt = int(state.get("attempt", 0))
    max_attempts = int(state.get("max_attempts", 3))

    if not latest:
        result, reason, judge = "needs_retry", "no tool result to evaluate", "heuristic"
    elif "ERROR" in latest:
        result, reason, judge = "needs_retry", "tool result reports an error", "heuristic"
    else:
        result, reason, judge = "success", "tool result looks usable", "heuristic"

    if result == "success" and _flag("LLM_JUDGE") and attempt < max_attempts:
        try:
            judge_llm = get_llm().with_structured_output(Judgement)
            raw = _invoke_llm(
                judge_llm,
                [
                    ("system", JUDGE_SYSTEM_PROMPT),
                    (
                        "human",
                        f"User request:\n{state.get('query', '')}\n\nTool result:\n{latest}",
                    ),
                ],
            )
            verdict = raw if isinstance(raw, Judgement) else Judgement.model_validate(raw)
            judge = "llm"
            if not verdict.sufficient:
                result = "needs_retry"
            reason = verdict.reason or reason
        except Exception as exc:  # noqa: BLE001 - keep the heuristic verdict on judge failure
            judge = f"llm_failed:{type(exc).__name__}"

    return {
        "evaluation_result": result,
        "messages": [f"evaluate:{result}"],
        "events": [
            make_event(
                "evaluate",
                "completed",
                f"evaluation={result}",
                latency_ms=_elapsed_ms(start),
                judge=judge,
                reason=reason,
                attempt=attempt,
            )
        ],
    }


def answer_node(state: AgentState) -> dict[str, Any]:
    """Generate the final response with an LLM, grounded in the collected context."""
    start = time.perf_counter()
    context = _build_context(state)
    errors: list[str] = []

    try:
        response = _invoke_llm(
            get_llm(temperature=0.2),
            [
                ("system", ANSWER_SYSTEM_PROMPT),
                ("human", f"CONTEXT\n{context}\n\nWrite the reply to the user."),
            ],
        )
        final_answer = _text_of(response)
        source = "llm"
    except Exception as exc:  # noqa: BLE001 - never lose the run because of a provider error
        tool_results = state.get("tool_results") or []
        evidence = tool_results[-1] if tool_results else "no tool evidence available"
        final_answer = (
            f"[degraded reply, LLM unavailable] Request: {state.get('query', '')} | "
            f"Evidence: {evidence}"
        )
        source = "fallback"
        errors.append(f"answer: LLM generation failed ({type(exc).__name__}: {exc})")

    if not final_answer:
        final_answer = "[empty LLM response] no reply could be generated for this request."

    update: dict[str, Any] = {
        "final_answer": final_answer,
        "messages": [f"answer:{source}"],
        "events": [
            make_event(
                "answer",
                "completed",
                "final answer generated",
                latency_ms=_elapsed_ms(start),
                source=source,
                chars=len(final_answer),
            )
        ],
    }
    if errors:
        update["errors"] = errors
    return update


def ask_clarification_node(state: AgentState) -> dict[str, Any]:
    """Ask for the missing information instead of hallucinating an answer.

    Also serves the rejected-approval branch, where it asks for a safer alternative.
    """
    start = time.perf_counter()
    query = state.get("query", "")
    approved, approval_summary = _approval_view(state)
    rejected = state.get("proposed_action") is not None and not approved

    if rejected:
        prompt = (
            f"The user asked: {query}\n"
            f"A human reviewer refused the action ({approval_summary}).\n"
            "Ask what safer alternative the user wants instead."
        )
        cause = "approval_rejected"
        fallback = (
            "A reviewer declined that action. Which safer alternative should I do instead, "
            "and on which account or order?"
        )
    else:
        prompt = f"The user asked: {query}\nAsk for the one detail that is missing."
        cause = "missing_info"
        fallback = (
            "Could you tell me which order or account this is about, and what outcome "
            "you expect?"
        )

    errors: list[str] = []
    try:
        response = _invoke_llm(
            get_llm(temperature=0.2),
            [("system", CLARIFY_SYSTEM_PROMPT), ("human", prompt)],
        )
        question = _text_of(response) or fallback
        source = "llm"
    except Exception as exc:  # noqa: BLE001 - a fixed question beats a dead run
        question = fallback
        source = "fallback"
        errors.append(f"clarify: LLM generation failed ({type(exc).__name__}: {exc})")

    update: dict[str, Any] = {
        "pending_question": question,
        "final_answer": question,
        "messages": [f"clarify:{cause}"],
        "events": [
            make_event(
                "clarify",
                "completed",
                "clarification requested",
                latency_ms=_elapsed_ms(start),
                cause=cause,
                source=source,
            )
        ],
    }
    if errors:
        update["errors"] = errors
    return update


def risky_action_node(state: AgentState) -> dict[str, Any]:
    """Prepare a risky action for human approval.

    Writes proposed_action only; nothing is executed until approval_node says so.
    """
    start = time.perf_counter()
    query = state.get("query", "").strip()
    proposed_action = f"Execute on behalf of the user: {query}"
    justification = (
        "This action has side effects that are hard to undo (money movement, data deletion, "
        "or an outbound customer message), so it needs human sign-off before execution."
    )

    return {
        "proposed_action": proposed_action,
        "risk_level": "high",
        "messages": ["risky_action:proposed"],
        "events": [
            make_event(
                "risky_action",
                "proposed",
                "risky action prepared for approval",
                latency_ms=_elapsed_ms(start),
                proposed_action=proposed_action,
                justification=justification,
            )
        ],
    }


def approval_node(state: AgentState) -> dict[str, Any]:
    """Human-in-the-loop approval step.

    Default: mock approval so tests and CI run offline. LANGGRAPH_INTERRUPT=true switches to a
    real ``interrupt()`` pause; MOCK_APPROVAL=false exercises the rejection branch.
    """
    start = time.perf_counter()
    proposed_action = state.get("proposed_action") or state.get("query", "")
    mode = "mock"

    if _flag("LANGGRAPH_INTERRUPT"):
        from langgraph.types import interrupt

        payload = interrupt(
            {
                "question": "Approve this action?",
                "proposed_action": proposed_action,
                "thread_id": state.get("thread_id"),
            }
        )
        mode = "interrupt"
        if isinstance(payload, dict):
            decision = ApprovalDecision(
                approved=bool(payload.get("approved", False)),
                reviewer=str(payload.get("reviewer", "human-reviewer")),
                comment=str(payload.get("comment", "")),
            )
        else:
            decision = ApprovalDecision(
                approved=bool(payload), reviewer="human-reviewer", comment=str(payload)
            )
    else:
        approved = _flag("MOCK_APPROVAL", default="true")
        decision = ApprovalDecision(
            approved=approved,
            reviewer="mock-reviewer",
            comment="auto-approved for offline run" if approved else "auto-rejected for testing",
        )

    return {
        "approval": decision.model_dump(),
        "messages": [f"approval:{'approved' if decision.approved else 'rejected'}"],
        "events": [
            make_event(
                "approval",
                "approved" if decision.approved else "rejected",
                f"human-in-the-loop decision ({mode})",
                latency_ms=_elapsed_ms(start),
                mode=mode,
                reviewer=decision.reviewer,
                approved=decision.approved,
            )
        ],
    }


def retry_or_fallback_node(state: AgentState) -> dict[str, Any]:
    """Record one retry attempt. route_after_retry bounds the loop with max_attempts."""
    start = time.perf_counter()
    attempt = int(state.get("attempt", 0)) + 1
    max_attempts = int(state.get("max_attempts", 3))
    tool_results = state.get("tool_results") or []
    latest = tool_results[-1] if tool_results else "no tool result yet"
    cause = latest if "ERROR" in latest else f"unsatisfactory result: {latest[:80]}"

    return {
        "attempt": attempt,
        "errors": [f"attempt {attempt}/{max_attempts} failed: {cause}"],
        "messages": [f"retry:{attempt}"],
        "events": [
            make_event(
                "retry",
                "retrying" if attempt < max_attempts else "exhausted",
                f"retry attempt {attempt} of {max_attempts}",
                latency_ms=_elapsed_ms(start),
                attempt=attempt,
                max_attempts=max_attempts,
            )
        ],
    }


def dead_letter_node(state: AgentState) -> dict[str, Any]:
    """Handle unresolvable failures after max retries: retry → fallback → dead letter."""
    start = time.perf_counter()
    attempt = int(state.get("attempt", 0))
    max_attempts = int(state.get("max_attempts", 3))
    errors = state.get("errors") or []
    last_error = errors[-1] if errors else "no error detail recorded"
    thread_id = state.get("thread_id", "unknown")

    final_answer = (
        f"I could not complete this request after {attempt} of {max_attempts} attempts, so it "
        f"has been escalated to a human operator. Last failure: {last_error}. "
        f"Quote reference {thread_id} when following up."
    )

    return {
        "final_answer": final_answer,
        "messages": ["dead_letter:escalated"],
        "events": [
            make_event(
                "dead_letter",
                "escalated",
                "max retries exceeded, request escalated",
                latency_ms=_elapsed_ms(start),
                attempt=attempt,
                max_attempts=max_attempts,
                last_error=last_error,
            )
        ],
    }


def finalize_node(state: AgentState) -> dict[str, Any]:
    """Emit a final audit event. All routes must pass through here before END."""
    start = time.perf_counter()
    return {
        "messages": ["finalize:done"],
        "events": [
            make_event(
                "finalize",
                "completed",
                "workflow finished",
                latency_ms=_elapsed_ms(start),
                route=state.get("route", ""),
                attempt=int(state.get("attempt", 0)),
                has_answer=bool(state.get("final_answer")),
                pending_question=bool(state.get("pending_question")),
            )
        ],
    }
