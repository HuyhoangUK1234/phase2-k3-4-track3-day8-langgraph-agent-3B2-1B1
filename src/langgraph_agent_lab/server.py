"""HTTP server behind the frontend console.

Serves the repo statically (so ``frontend/index.html`` can still read ``outputs/*.json``) and
adds three endpoints that drive one live thread through the compiled graph:

``GET  /api/health``   what the server can do -- LLM provider, HITL mode.
``POST /api/chat``     run one query. Returns the transcript turns plus a run summary. If the
                       graph pauses at ``approval``, the response carries ``pending`` instead
                       of a finished answer.
``POST /api/approve``  resume a paused thread with the reviewer's decision.

Each chat message runs on its OWN ``thread_id``. That keeps every run independent -- an
``attempt`` counter left over from a previous retry loop must never leak into the next
question -- while the checkpointer still holds the thread so ``interrupt()`` can resume it.

Graph invocations are serialized behind a lock: this is a single-operator demo console, and
sharing one MemorySaver across concurrent supersteps is not worth the risk.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .state import Route, Scenario, initial_state
from .transcripts import transcript_from_state

_MAX_BODY = 64 * 1024
_LOCK = threading.Lock()
_GRAPH: Any = None


def _repo_root() -> Path:
    # server.py -> langgraph_agent_lab -> src -> project root
    return Path(__file__).resolve().parents[2]


def _graph() -> Any:  # noqa: ANN401
    """Compile once, reuse. MemorySaver is required for interrupt/resume to work."""
    global _GRAPH
    if _GRAPH is None:
        from langgraph.checkpoint.memory import MemorySaver

        from .graph import build_graph

        _GRAPH = build_graph(checkpointer=MemorySaver())
    return _GRAPH


def _provider() -> str:
    if os.getenv("GEMINI_API_KEY"):
        return "gemini"
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    return "none"


def _summary(state: dict[str, Any]) -> dict[str, Any]:
    """The same counters metrics.py derives, for one live run."""
    events = state.get("events") or []
    nodes = [e.get("node", "unknown") for e in events]
    sources = [
        (e.get("metadata") or {}).get("source")
        for e in events
        if (e.get("metadata") or {}).get("source")
    ]
    return {
        "route": state.get("route") or "",
        "risk_level": state.get("risk_level") or "",
        "attempt": int(state.get("attempt", 0)),
        "max_attempts": int(state.get("max_attempts", 3)),
        "nodes_visited": len(nodes),
        "retry_count": sum(1 for n in nodes if n == "retry"),
        "interrupt_count": sum(1 for n in nodes if n == "approval"),
        "latency_ms": sum(int(e.get("latency_ms", 0) or 0) for e in events),
        "approval": state.get("approval"),
        "pending_question": state.get("pending_question"),
        "source": "llm" if "llm" in sources else ("fallback" if sources else ""),
        "errors": [str(e) for e in (state.get("errors") or [])],
    }


def _interrupt_payload(result: dict[str, Any]) -> dict[str, Any] | None:
    """Pull the pause request out of an invoke result, if the graph stopped at approval."""
    raw = result.get("__interrupt__")
    if not raw:
        return None
    first = raw[0] if isinstance(raw, (list, tuple)) else raw
    value = getattr(first, "value", first)
    return value if isinstance(value, dict) else {"question": str(value)}


def _respond(
    state: dict[str, Any],
    thread_id: str,
    pending: dict[str, Any] | None,
) -> dict[str, Any]:
    turns = transcript_from_state(state)
    if pending:
        # The interrupt fires inside approval_node before it returns, so no approval event
        # exists yet. Add the card the reviewer has to act on.
        turns.append({
            "t": "approval",
            "title": "Cần người duyệt",
            "body": str(pending.get("proposed_action") or state.get("proposed_action") or ""),
            "question": str(pending.get("question") or "Approve this action?"),
        })
    return {
        "thread_id": thread_id,
        "turns": turns,
        "pending": pending,
        "summary": _summary(state),
    }


def run_query(query: str) -> dict[str, Any]:
    """Start a fresh thread and run one user query through the graph."""
    graph = _graph()
    thread_id = f"live-{uuid.uuid4().hex[:8]}"
    scenario = Scenario(id=thread_id, query=query, expected_route=Route.SIMPLE)
    state = initial_state(scenario)
    state["thread_id"] = thread_id
    config = {"configurable": {"thread_id": thread_id}}

    with _LOCK:
        result = graph.invoke(state, config=config)
        pending = _interrupt_payload(result)
        values = graph.get_state(config).values if pending else result
    return _respond(values, thread_id, pending)


def resume_thread(thread_id: str, approved: bool, reviewer: str, comment: str) -> dict[str, Any]:
    """Deliver a reviewer decision to a thread paused at approval."""
    from langgraph.types import Command

    graph = _graph()
    config = {"configurable": {"thread_id": thread_id}}
    payload = {"approved": approved, "reviewer": reviewer, "comment": comment}

    with _LOCK:
        result = graph.invoke(Command(resume=payload), config=config)
        pending = _interrupt_payload(result)
        values = graph.get_state(config).values if pending else result
    return _respond(values, thread_id, pending)


class ConsoleHandler(SimpleHTTPRequestHandler):
    """Static files for the console, plus the /api routes that run the graph."""

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: ANN401
        pass  # the CLI prints what matters; per-request noise buries it

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > _MAX_BODY:
            return {}
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def end_headers(self) -> None:
        # outputs/*.json is rewritten by every run; never let the browser cache it.
        if self.path.startswith("/outputs/"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler naming
        if self.path == "/api/health":
            self._send_json({
                "provider": _provider(),
                "interrupt": os.getenv("LANGGRAPH_INTERRUPT", "").lower() in {"1", "true", "yes"},
                "mock_approval": os.getenv("MOCK_APPROVAL", "true").lower() in {"1", "true", "yes"},
            })
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler naming
        if self.path not in {"/api/chat", "/api/approve"}:
            self._send_json({"error": "unknown endpoint"}, status=404)
            return

        payload = self._read_json()
        try:
            if self.path == "/api/chat":
                query = str(payload.get("query", "")).strip()
                if not query:
                    self._send_json({"error": "query rỗng"}, status=400)
                    return
                self._send_json(run_query(query))
            else:
                thread_id = str(payload.get("thread_id", "")).strip()
                if not thread_id:
                    self._send_json({"error": "thiếu thread_id"}, status=400)
                    return
                self._send_json(resume_thread(
                    thread_id,
                    approved=bool(payload.get("approved", False)),
                    reviewer=str(payload.get("reviewer") or "human-reviewer"),
                    comment=str(payload.get("comment") or ""),
                ))
        except Exception as exc:  # noqa: BLE001 - a failed run must not kill the server
            self._send_json({"error": f"{type(exc).__name__}: {exc}"}, status=500)


def serve(host: str = "127.0.0.1", port: int = 8080) -> None:
    """Block serving the console until interrupted."""
    handler = partial(ConsoleHandler, directory=str(_repo_root()))
    with ThreadingHTTPServer((host, port), handler) as httpd:
        httpd.serve_forever()
