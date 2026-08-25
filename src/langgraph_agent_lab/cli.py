"""CLI for the lab."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any

import typer
import yaml  # type: ignore[import-untyped]
from langchain_core.runnables import RunnableConfig

from .graph import build_graph
from .llm import load_env
from .metrics import (
    MetricsReport,
    evaluate_metrics,
    metric_from_state,
    summarize_metrics,
    write_evaluation,
    write_metrics,
)
from .persistence import build_checkpointer
from .report import write_report
from .scenarios import load_scenarios
from .state import initial_state
from .transcripts import (
    extract_state_history_log,
    transcript_from_state,
    write_state_history,
    write_transcripts,
)

app = typer.Typer(no_args_is_help=True)


def _has_state_history(graph: Any, config: RunnableConfig) -> bool:  # noqa: ANN401
    """Return whether the checkpointer recorded multiple snapshots for this thread."""
    try:
        return sum(1 for _ in graph.get_state_history(config)) >= 2
    except (AttributeError, RuntimeError, ValueError):
        return False


@app.command("run-scenarios")
def run_scenarios(
    config: Annotated[Path, typer.Option("--config")],
    output: Annotated[Path, typer.Option("--output")],
) -> None:
    """Run all grading scenarios and write metrics JSON."""
    load_env(override=True)
    cfg = yaml.safe_load(config.read_text(encoding="utf-8"))
    scenarios = load_scenarios(cfg["scenarios_path"])
    checkpointer = build_checkpointer(cfg.get("checkpointer", "memory"), cfg.get("database_url"))
    graph = build_graph(checkpointer=checkpointer)
    metrics = []
    transcripts: dict[str, list[dict[str, Any]]] = {}
    state_histories: dict[str, list[dict[str, Any]]] = {}
    history_checks: list[bool] = []
    for scenario in scenarios:
        typer.echo(f"Running {scenario.id}...")
        state = initial_state(scenario)
        run_config: RunnableConfig = {"configurable": {"thread_id": state["thread_id"]}}
        final_state = graph.invoke(state, config=run_config)
        history_checks.append(_has_state_history(graph, run_config))
        state_histories[scenario.id] = extract_state_history_log(graph, run_config)
        typer.echo(
            f"Finished {scenario.id}: route={final_state.get('route')} "
            f"errors={len(final_state.get('errors') or [])}"
        )
        metrics.append(
            metric_from_state(
                final_state,
                scenario.expected_route.value,
                scenario.requires_approval,
            )
        )
        transcripts[scenario.id] = transcript_from_state(final_state)

    report = summarize_metrics(
        metrics, resume_success=bool(history_checks) and all(history_checks)
    )
    write_metrics(report, output)
    evaluation_path = output.with_name("evaluation.json")
    write_evaluation(evaluate_metrics(report), evaluation_path)
    transcripts_path = output.with_name("transcripts.json")
    write_transcripts(transcripts, transcripts_path)
    state_history_path = output.with_name("state_history.json")
    write_state_history(state_histories, state_history_path)
    if cfg.get("report_path"):
        write_report(report, cfg["report_path"])
    typer.echo(f"Wrote metrics to {output}")
    typer.echo(f"Wrote evaluation to {evaluation_path}")
    typer.echo(f"Wrote transcripts to {transcripts_path}")
    typer.echo(f"Wrote standard state history log to {state_history_path}")


@app.command("validate-metrics")
def validate_metrics(metrics: Annotated[Path, typer.Option("--metrics")]) -> None:
    """Validate metrics JSON schema for grading."""
    payload = json.loads(metrics.read_text(encoding="utf-8"))
    report = MetricsReport.model_validate(payload)
    if report.total_scenarios < 6:
        raise typer.BadParameter("Expected at least 6 scenarios")
    typer.echo(f"Metrics valid. success_rate={report.success_rate:.2%}")


@app.command("serve")
def serve_console(
    port: Annotated[int, typer.Option("--port", help="Cổng HTTP")] = 8080,
    host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
    interrupt: Annotated[
        bool,
        typer.Option("--interrupt/--no-interrupt", help="Dừng thật ở approval để người duyệt"),
    ] = True,
) -> None:
    """Serve the frontend console with a live chat endpoint."""
    from .llm import load_env
    from .server import _provider, serve

    load_env()
    # The console is interactive, so real HITL pauses are the useful default here; the CLI
    # scenario runner keeps the offline mock approval.
    os.environ["LANGGRAPH_INTERRUPT"] = "true" if interrupt else "false"

    typer.echo(f"Console:  http://{host}:{port}/frontend/")
    typer.echo(f"LLM:      {_provider()}")
    typer.echo(f"Approval: {'interrupt (chờ người duyệt)' if interrupt else 'mock (tự duyệt)'}")
    try:
        serve(host=host, port=port)
    except KeyboardInterrupt:
        typer.echo("Đã dừng server.")


if __name__ == "__main__":
    app()
