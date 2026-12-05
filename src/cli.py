from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import typer
from dotenv import load_dotenv
from rich.console import Console

from src.config import load_config
from src.llm import ModelClient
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


if __name__ == "__main__":
    app()
