"""Turn a finished run state into the transcript shape the frontend console reads.

``outputs/metrics.json`` answers "how did the run score"; this module answers "what actually
happened inside one thread". It is a pure projection of :class:`AgentState` -- it never invents
content, so anything shown in the UI can be traced back to an event the graph emitted.

The audit trail is already ordered: ``state["events"]`` is append-only, one entry per node visit.
Walking it in order reproduces the run, and three of those nodes carry user-visible text:

* ``answer`` / ``dead_letter`` -> ``final_answer``
* ``clarify`` -> ``pending_question``
* ``approval`` -> the HITL card, built from ``proposed_action`` + ``approval``

Turn shapes consumed by ``frontend/index.html``::

    {"t": "user",     "text": ..., "time": ...}
    {"t": "node",     "node": ..., "detail": ...}
    {"t": "agent",    "name": ..., "text": ..., "time": ...}
    {"t": "approval", "title": ..., "body": ..., "decided": ...}
    {"t": "errors",   "items": [...]}
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Nodes whose visit puts a message from the agent on screen.
_TEXT_NODES = ("answer", "clarify", "dead_letter")

# Event metadata worth showing on the trace line, in display order.
_DETAIL_KEYS = ("source", "attempt", "cause", "mode", "reviewer", "route")


def _elapsed_label(ms: int) -> str:
    """Relative clock for a turn. Events record durations, not wall-clock timestamps."""
    if ms < 1000:
        return f"+{ms} ms"
    return f"+{ms / 1000:.1f}s"


def _node_detail(event: dict[str, Any]) -> str:
    """One trace line: what the node did, how long it took, and the metadata that explains it."""
    bits: list[str] = []
    message = str(event.get("message", "")).strip()
    event_type = str(event.get("event_type", "")).strip()
    if event_type and event_type != "completed":
        bits.append(event_type)
    if message:
        bits.append(message)

    metadata = event.get("metadata") or {}
    for key in _DETAIL_KEYS:
        if key in metadata and metadata[key] not in ("", None):
            bits.append(f"{key}={metadata[key]}")

    latency = int(event.get("latency_ms", 0) or 0)
    if latency:
        bits.append(f"{latency} ms")
    return " · ".join(bits) or "—"


def _approval_turn(state: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    metadata = event.get("metadata") or {}
    approval = state.get("approval") if isinstance(state.get("approval"), dict) else {}
    approved = bool(metadata.get("approved", (approval or {}).get("approved", False)))
    reviewer = str(metadata.get("reviewer", (approval or {}).get("reviewer", "unknown")))
    comment = str((approval or {}).get("comment", "")).strip()

    verdict = "Đã duyệt" if approved else "Từ chối"
    decided = f"{verdict} bởi {reviewer}"
    if comment:
        decided += f" · {comment}"

    return {
        "t": "approval",
        "title": "Cần người duyệt" if approved else "Người duyệt đã từ chối",
        "body": str(state.get("proposed_action") or state.get("query", "")),
        "decided": decided,
    }


def transcript_from_state(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Project one finished run state into an ordered list of transcript turns."""
    events: list[dict[str, Any]] = list(state.get("events") or [])
    turns: list[dict[str, Any]] = []

    query = str(state.get("query", "")).strip()
    if query:
        turns.append({"t": "user", "text": query, "time": "+0 ms"})

    # Only the last text-producing node holds the text that survived in state; earlier ones
    # were overwritten, so they stay as trace lines rather than showing a stale message.
    last_text_idx = max(
        (i for i, e in enumerate(events) if e.get("node") in _TEXT_NODES),
        default=-1,
    )

    elapsed = 0
    for i, event in enumerate(events):
        node = str(event.get("node", "unknown"))
        elapsed += int(event.get("latency_ms", 0) or 0)

        if node == "approval":
            turns.append({"t": "node", "node": node, "detail": _node_detail(event)})
            turns.append(_approval_turn(state, event))
            continue

        turns.append({"t": "node", "node": node, "detail": _node_detail(event)})

        if i == last_text_idx:
            text = state.get("pending_question") if node == "clarify" else None
            text = text or state.get("final_answer") or ""
            if text:
                turns.append({
                    "t": "agent",
                    "name": "Agent",
                    "text": str(text),
                    "time": _elapsed_label(elapsed),
                })

    errors = [str(e) for e in (state.get("errors") or [])]
    if errors:
        turns.append({"t": "errors", "items": errors})

    return turns


def write_transcripts(
    transcripts: dict[str, list[dict[str, Any]]],
    output_path: str | Path,
) -> None:
    """Write ``{scenario_id: [turn, ...]}`` for the frontend console."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(transcripts, indent=2, ensure_ascii=False), encoding="utf-8")


def extract_state_history_log(graph: Any, config: Any) -> list[dict[str, Any]]:  # noqa: ANN401
    """Extract standard LangGraph state history snapshots for a thread run.

    Provides an idiomatic LangGraph view of state progression over time without
    relying on custom state audit reducers.
    """
    try:
        snapshots = list(graph.get_state_history(config))
    except (AttributeError, RuntimeError, ValueError):
        return []

    # Snapshots are yielded newest first; reverse to chronological order
    snapshots.reverse()

    history_log: list[dict[str, Any]] = []
    for snapshot in snapshots:
        metadata = getattr(snapshot, "metadata", {}) or {}
        writes = metadata.get("writes", {})
        node_name = (
            list(writes.keys())[0] if isinstance(writes, dict) and writes else "START"
        )

        raw_values = getattr(snapshot, "values", {}) or {}
        lean_values = {
            k: v for k, v in raw_values.items() if k not in ("events", "messages")
        }

        history_log.append({
            "step": metadata.get("step", 0),
            "node": node_name,
            "writes": writes,
            "next_nodes": list(getattr(snapshot, "next", ())),
            "values": lean_values,
            "created_at": getattr(snapshot, "created_at", None),
        })

    return history_log


def write_state_history(
    state_histories: dict[str, list[dict[str, Any]]],
    output_path: str | Path,
) -> None:
    """Write standard state history log for all scenarios to JSON."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(state_histories, indent=2, ensure_ascii=False), encoding="utf-8"
    )

