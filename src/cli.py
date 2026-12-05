from __future__ import annotations

import json
from datetime import datetime, timezone
from difflib import unified_diff
from pathlib import Path
from typing import Optional

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.config import ProfileName, load_config
from src.llm import ModelClient
from src.loop import AgencyLoop
from src.schemas import RunState
from src.trace import TraceLedger

app = typer.Typer(add_completion=False, no_args_is_help=True)
console = Console()


@app.callback()
def main() -> None:
    """Agency-in-a-box CLI."""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


@app.command()
def smoke(role: str = "curator") -> None:
    """Live one-shot completion; writes runs/<run_id>/trace.jsonl."""
    load_dotenv()
    cfg = load_config(profile="sample", repo_root=_repo_root())
    run_id = f"smoke_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    trace_path = _repo_root() / "runs" / run_id / "trace.jsonl"
    ledger = TraceLedger(trace_path)
    client = ModelClient(cfg, run_id=run_id, ledger=ledger)
    result = client.complete(
        role,
        [{"role": "user", "content": "Reply with exactly: pong"}],
        step="smoke",
    )
    console.print(f"[bold green]{result.content}[/bold green]")
    console.print(f"model={result.model} cost=${result.usd_cost:.6f}")
    console.print(f"trace={trace_path}")


@app.command("run")
def run_cmd(
    profile: ProfileName = typer.Option("sample", "--profile"),
    brief: Optional[str] = typer.Option(None, "--brief"),
    resume: Optional[str] = typer.Option(None, "--resume"),
    replay_from: Optional[str] = typer.Option(
        None,
        "--replay-from",
        help="Step to replay from (e.g. gate). Pass run_id as argument.",
    ),
    run_id: Optional[str] = typer.Argument(
        None,
        help="run_id when using --replay-from gate <run_id>",
    ),
) -> None:
    """Run the agency loop, resume a run, or replay from gate."""
    load_dotenv()
    root = _repo_root()
    cfg = load_config(profile=profile, repo_root=root)
    runs_dir = root / "runs"

    if resume:
        rid = resume
        trace_path = runs_dir / rid / "trace.jsonl"
        ledger = TraceLedger(trace_path)
        client = ModelClient(cfg, run_id=rid, ledger=ledger)
        loop = AgencyLoop(cfg, client, runs_dir)
        state = loop.resume(rid)
    elif replay_from:
        if replay_from != "gate":
            raise typer.BadParameter("--replay-from only supports 'gate' in Phase 1")
        if not run_id:
            raise typer.BadParameter("run_id argument required with --replay-from gate")
        rid = run_id
        trace_path = runs_dir / rid / "trace.jsonl"
        ledger = TraceLedger(trace_path)
        client = ModelClient(cfg, run_id=rid, ledger=ledger)
        loop = AgencyLoop(cfg, client, runs_dir)
        state = loop.replay_from_gate(rid)
    else:
        if not brief:
            raise typer.BadParameter("--brief is required for a new run")
        rid = f"run_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        trace_path = runs_dir / rid / "trace.jsonl"
        ledger = TraceLedger(trace_path)
        client = ModelClient(cfg, run_id=rid, ledger=ledger)
        loop = AgencyLoop(cfg, client, runs_dir)
        state = loop.start(brief, run_id=rid)

    console.print(f"[bold]run_id[/bold]={state.run_id} status={state.status}")
    console.print(f"state={runs_dir / state.run_id / 'state.json'}")
    if state.termination_reason:
        console.print(f"reason={state.termination_reason}")


def _load_trace(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


@app.command("inspect")
def inspect_cmd(run_id: str) -> None:
    """Rich dashboard: timeline, costs, draft diff, judge scorecard."""
    root = _repo_root()
    run_dir = root / "runs" / run_id
    state_path = run_dir / "state.json"
    if not state_path.exists():
        raise typer.BadParameter(f"no state.json for run_id={run_id}")

    state = RunState.model_validate_json(state_path.read_text(encoding="utf-8"))
    traces = _load_trace(run_dir / "trace.jsonl")

    console.print(Panel(f"[bold]{run_id}[/bold]  status={state.status}", title="Run"))

    timeline = Table(title="Step timeline")
    timeline.add_column("#", style="dim")
    timeline.add_column("step")
    timeline.add_column("role")
    timeline.add_column("model")
    timeline.add_column("ok")
    for i, row in enumerate(traces, start=1):
        timeline.add_row(
            str(i),
            str(row.get("step", "")),
            str(row.get("role", "")),
            str(row.get("model", "")),
            "yes" if row.get("ok") else "no",
        )
    console.print(timeline)

    costs = Table(title="Tokens / USD")
    costs.add_column("step")
    costs.add_column("in", justify="right")
    costs.add_column("cached", justify="right")
    costs.add_column("thinking", justify="right")
    costs.add_column("out", justify="right")
    costs.add_column("USD", justify="right")
    for row in traces:
        costs.add_row(
            str(row.get("step", "")),
            str(row.get("input_tokens", 0)),
            str(row.get("cached_tokens", 0)),
            str(row.get("thinking_tokens", 0)),
            str(row.get("output_tokens", 0)),
            f"{float(row.get('usd_cost', 0.0)):.6f}",
        )
    console.print(costs)

    draft1 = state.attempts[0].text if state.attempts else ""
    final = state.final_draft or (state.attempts[-1].text if state.attempts else "")
    diff_lines = list(
        unified_diff(
            draft1.splitlines(),
            final.splitlines(),
            fromfile="draft_1",
            tofile="final_draft",
            lineterm="",
        )
    )
    diff_text = "\n".join(diff_lines) if diff_lines else "(no diff — single draft or identical)"
    console.print(Panel(Text(diff_text), title="Unified diff Draft 1 → Final"))

    latest = state.attempts[-1].gate if state.attempts else None
    tier2 = latest.tier2 if latest else None
    if tier2 is None:
        console.print(Panel("Judge scorecard: skipped (tier2 null)", title="/30 Judge"))
    else:
        score = Table(title=f"/30 Judge  total={tier2.total_score}  passed={tier2.passed}")
        score.add_column("dimension")
        score.add_column("score", justify="right")
        score.add_column("floor", justify="right")
        score.add_column("floor_ok")
        score.add_column("rationale")
        for d in tier2.dimensions:
            score.add_row(
                d.dimension,
                str(d.score),
                str(d.floor),
                "yes" if d.passed_floor else "no",
                d.rationale[:80],
            )
        console.print(score)
        console.print(f"summary: {tier2.summary}")


if __name__ == "__main__":
    app()
