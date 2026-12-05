from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
from dotenv import load_dotenv
from rich.console import Console

from src.config import ProfileName, load_config
from src.llm import ModelClient
from src.loop import AgencyLoop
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


if __name__ == "__main__":
    app()
