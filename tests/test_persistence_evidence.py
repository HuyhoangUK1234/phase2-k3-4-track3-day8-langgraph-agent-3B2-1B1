"""Persistence Evidence and Crash Recovery verification tests.

Demonstrates:
1. SQLite checkpointer writes state snapshots to persistent storage on disk.
2. State history retrieval (`get_state_history()`) allows time travel inspection.
3. Crash recovery and resume from previous checkpoints using thread_id.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from langgraph_agent_lab.persistence import build_checkpointer
from langgraph_agent_lab.state import AgentState, make_event


def test_sqlite_checkpointer_persists_to_file() -> None:
    """Verify that SqliteSaver writes actual sqlite tables and checkpoints to disk."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_checkpoints.sqlite")
        checkpointer = build_checkpointer("sqlite", database_url=db_path)
        assert checkpointer is not None

        # Build a minimal test graph
        def step1(state: AgentState) -> dict[str, Any]:
            return {"messages": ["step1_done"], "events": [make_event("step1", "done", "step1")]}

        def step2(state: AgentState) -> dict[str, Any]:
            return {"final_answer": "complete", "events": [make_event("step2", "done", "step2")]}

        builder = StateGraph(AgentState)
        builder.add_node("step1", step1)
        builder.add_node("step2", step2)
        builder.add_edge(START, "step1")
        builder.add_edge("step1", "step2")
        builder.add_edge("step2", END)

        graph = builder.compile(checkpointer=checkpointer)

        thread_id = "thread-persist-test-1"
        config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
        init_state: AgentState = {
            "thread_id": thread_id,
            "query": "hello persistence",
            "messages": [],
            "events": [],
        }

        result = graph.invoke(init_state, config=config)
        assert result["final_answer"] == "complete"

        # Verify sqlite file exists on disk and is non-empty
        assert os.path.exists(db_path)
        assert os.path.getsize(db_path) > 0

        # Verify sqlite tables exist
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = [row[0] for row in cursor.fetchall()]
        assert "checkpoints" in tables or "checkpoint_blobs" in tables or len(tables) > 0
        conn.close()

        # Close checkpointer connection on Windows
        if checkpointer is not None:
            conn_obj = getattr(checkpointer, "conn", None)
            if conn_obj is not None:
                conn_obj.close()


def test_state_history_time_travel() -> None:
    """Verify get_state_history retrieves past state snapshots in reverse chronological order."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_history.sqlite")
        checkpointer = build_checkpointer("sqlite", database_url=db_path)
        assert checkpointer is not None

        def node_a(state: AgentState) -> dict[str, Any]:
            return {"attempt": 1, "messages": ["at_node_a"]}

        def node_b(state: AgentState) -> dict[str, Any]:
            return {"attempt": 2, "messages": ["at_node_b"]}

        builder = StateGraph(AgentState)
        builder.add_node("node_a", node_a)
        builder.add_node("node_b", node_b)
        builder.add_edge(START, "node_a")
        builder.add_edge("node_a", "node_b")
        builder.add_edge("node_b", END)

        graph = builder.compile(checkpointer=checkpointer)

        thread_id = "thread-time-travel"
        config: RunnableConfig = {"configurable": {"thread_id": thread_id}}
        init_state: AgentState = {
            "thread_id": thread_id,
            "query": "history test",
            "attempt": 0,
            "messages": [],
            "events": [],
        }

        graph.invoke(init_state, config=config)

        # Retrieve state history
        history = list(graph.get_state_history(config))
        assert len(history) >= 2, "Should have recorded multiple state checkpoints"

        # The latest state should be final (attempt == 2)
        latest = history[0]
        assert latest.values.get("attempt") == 2

        # Earliest state should have attempt == 0 or 1
        earlier = history[-1]
        assert earlier.values.get("attempt") in (0, 1, None)

        if checkpointer is not None:
            conn_obj = getattr(checkpointer, "conn", None)
            if conn_obj is not None:
                conn_obj.close()


def test_crash_recovery_and_resume() -> None:
    """Verify that after a simulated process termination, a new graph instance resumes state."""
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "test_crash_recovery.sqlite")
        thread_id = "thread-crash-resume"
        config: RunnableConfig = {"configurable": {"thread_id": thread_id}}

        # Session 1: Run step 1 and save checkpoint
        cp1 = build_checkpointer("sqlite", database_url=db_path)
        assert cp1 is not None

        def step_one(state: AgentState) -> dict[str, Any]:
            return {"messages": ["checkpoint_saved_before_crash"]}

        b1 = StateGraph(AgentState)
        b1.add_node("step_one", step_one)
        b1.add_edge(START, "step_one")
        b1.add_edge("step_one", END)
        g1 = b1.compile(checkpointer=cp1)

        init_state: AgentState = {
            "thread_id": thread_id,
            "query": "crash recovery test",
            "messages": [],
            "events": [],
        }
        g1.invoke(init_state, config=config)

        # Simulate Crash: explicitly close cp1 connection
        conn_obj1 = getattr(cp1, "conn", None)
        if conn_obj1 is not None:
            conn_obj1.close()
        del g1
        del cp1

        # Session 2: New process opens same SQLite file and inspects thread_id
        cp2 = build_checkpointer("sqlite", database_url=db_path)
        assert cp2 is not None
        b2 = StateGraph(AgentState)
        b2.add_node("step_one", step_one)
        b2.add_edge(START, "step_one")
        b2.add_edge("step_one", END)
        g2 = b2.compile(checkpointer=cp2)

        recovered_state = g2.get_state(config)
        assert recovered_state is not None
        assert "checkpoint_saved_before_crash" in recovered_state.values.get("messages", [])

        conn_obj2 = getattr(cp2, "conn", None)
        if conn_obj2 is not None:
            conn_obj2.close()
