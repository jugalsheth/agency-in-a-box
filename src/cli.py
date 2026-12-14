from __future__ import annotations

import json
from datetime import date, datetime, timezone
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
from src.derivatives import check_claim_fidelity, generate_derivatives
from src.feedback import apply_proposal, summarize_feedback, write_proposals
from src.llm import ModelClient
from src.loop import AgencyLoop
from src.memory import MemoryStore
from src.outcomes import (
    OutcomesError,
    add_outcome,
    import_metrics_csv,
    metrics_csv_template,
    write_demo_fixture,
)
from src.pack import export_pack_zip, load_pack
from src.persist import atomic_write_text
from src.profile_init import ProfileSpec, resolve_private_base, scaffold_profile
from src.publish_check import HashMismatchError, current_rule_commit_sha, verify_hash
from src.review import apply_review
from src.runtime_paths import demo_runs_dir, is_checkout, resource_root
from src.schemas import (
    FeedbackSummary,
    MemoryLookupResult,
    MomentItem,
    RunState,
    TelemetrySummary,
    TopicEntry,
)
from src.telemetry import summarize_telemetry
from src.trace import TraceLedger

app = typer.Typer(add_completion=False, no_args_is_help=True)
memory_app = typer.Typer(help="Memory bank inspection")
app.add_typer(memory_app, name="memory")
feedback_app = typer.Typer(help="Aggregate human review feedback")
app.add_typer(feedback_app, name="feedback")
telemetry_app = typer.Typer(help="Aggregate run telemetry from state + traces")
app.add_typer(telemetry_app, name="telemetry")
profile_app = typer.Typer(help="Private profile scaffolding")
app.add_typer(profile_app, name="profile")
pack_app = typer.Typer(help="ContentPack inspection and export")
app.add_typer(pack_app, name="pack")
outcome_app = typer.Typer(help="Manual publish outcome write-back")
app.add_typer(outcome_app, name="outcome")
console = Console()


@app.callback()
def main() -> None:
    """Agency-in-a-box CLI."""


def _repo_root() -> Path:
    return resource_root()


@app.command("demo")
def demo_cmd(
    refresh: bool = typer.Option(
        False,
        "--refresh-catalog",
        help="Rewrite examples/demo/replay.json from code defaults",
    ),
) -> None:
    """Zero-key full pack pipeline against recorded fixtures ($0, no API keys)."""
    from src.demo import refresh_catalog, run_demo
    from src.formats import CORE_FORMATS

    root = _repo_root()
    if refresh:
        if not is_checkout(root):
            console.print("[red]--refresh-catalog is clone-only[/red]")
            raise typer.Exit(code=2)
        path = refresh_catalog(root)
        console.print(f"[dim]refreshed catalog[/dim] {path}")
    result = run_demo(
        repo_root=root, runs_dir=demo_runs_dir(root), formats=list(CORE_FORMATS)
    )
    console.print(f"[bold]{result['banner']}[/bold]")
    surfaces = ",".join(list(result["surfaces"] or []))  # type: ignore[arg-type]
    console.print(
        f"status={result['status']} pack={result['pack_status']} "
        f"surfaces={surfaces} "
        f"budget_usd={result['budget_usd']:.2f} "
        f"trace_usd={result['trace_usd']:.2f}"
    )
    if result.get("export_zip"):
        console.print(f"export={result['export_zip']}")
    if result["status"] != "PASSED_GATE" or result.get("pack_status") != "complete":
        raise typer.Exit(code=1)
    if float(result["budget_usd"]) != 0.0 or float(result["trace_usd"]) != 0.0:
        console.print("[red]demo spent money — fixture drift[/red]")
        raise typer.Exit(code=1)


@app.command("studio")
def studio_cmd(
    api_port: int = typer.Option(8000, "--api-port"),
    web_port: int = typer.Option(3000, "--web-port"),
) -> None:
    """Boot the localhost API + Studio from a clone (Ctrl-C stops both)."""
    from src.studio import StudioError, build_studio_plan, run_studio

    try:
        plan = build_studio_plan(
            _repo_root(), api_port=api_port, web_port=web_port
        )
    except StudioError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=2) from exc
    console.print(f"Studio: {plan.web_url}")
    console.print(f"API:    {plan.api_url} (no auth; localhost only)")
    console.print("Press Ctrl-C to stop both.")
    code = run_studio(plan)
    if code:
        raise typer.Exit(code=code)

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


def _parse_as_of(value: str | None) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise typer.BadParameter("--as-of must be YYYY-MM-DD") from exc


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
    force: bool = typer.Option(False, "--force", help="Bypass duplicate-topic stop"),
    as_of: Optional[str] = typer.Option(
        None,
        "--as-of",
        help="Memory as-of date YYYY-MM-DD (default: today UTC)",
    ),
    url: Optional[list[str]] = typer.Option(
        None,
        "--url",
        help="Source URL to fetch before curation (repeatable).",
    ),
    text_file: Optional[list[Path]] = typer.Option(
        None,
        "--text-file",
        help="Path to pasted source text (repeatable).",
        exists=True,
        dir_okay=False,
        readable=True,
    ),
    pack: bool = typer.Option(
        True,
        "--pack/--no-pack",
        help="Assemble a multi-surface ContentPack after the primary passes the gate.",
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
    as_of_date = _parse_as_of(as_of)

    if resume:
        rid = resume
        trace_path = runs_dir / rid / "trace.jsonl"
        ledger = TraceLedger(trace_path)
        client = ModelClient(cfg, run_id=rid, ledger=ledger)
        loop = AgencyLoop(cfg, client, runs_dir, ledger=ledger)
        state = loop.resume(rid, as_of=as_of_date)
    elif replay_from:
        if replay_from != "gate":
            raise typer.BadParameter("--replay-from only supports 'gate' in Phase 1")
        if not run_id:
            raise typer.BadParameter("run_id argument required with --replay-from gate")
        rid = run_id
        trace_path = runs_dir / rid / "trace.jsonl"
        ledger = TraceLedger(trace_path)
        client = ModelClient(cfg, run_id=rid, ledger=ledger)
        loop = AgencyLoop(cfg, client, runs_dir, ledger=ledger)
        state = loop.replay_from_gate(rid)
    else:
        if not brief:
            raise typer.BadParameter("--brief is required for a new run")
        text_blobs: list[str] = []
        for path in text_file or []:
            text_blobs.append(path.read_text(encoding="utf-8"))
        rid = f"run_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        trace_path = runs_dir / rid / "trace.jsonl"
        ledger = TraceLedger(trace_path)
        client = ModelClient(cfg, run_id=rid, ledger=ledger)
        loop = AgencyLoop(cfg, client, runs_dir, ledger=ledger)
        state = loop.start(
            brief,
            run_id=rid,
            as_of=as_of_date,
            force=force,
            urls=list(url or []),
            text_blobs=text_blobs,
            build_pack=pack,
        )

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

    if state.memory is not None:
        console.print(_memory_panel(state.memory))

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
        score.add_column("rationale", overflow="fold")
        for d in tier2.dimensions:
            score.add_row(
                d.dimension,
                str(d.score),
                str(d.floor),
                "yes" if d.passed_floor else "no",
                d.rationale,
            )
        console.print(score)
        console.print(f"summary: {tier2.summary}")


def _memory_panel(memory: MemoryLookupResult) -> Panel:
    lines: list[str] = []
    if memory.duplicate_topic is None:
        lines.append("Duplicate check: clear (no duplicate)")
    else:
        dup = memory.duplicate_topic
        lines.append(
            f"Duplicate check: HIT {dup.topic_id} ({dup.topic}) "
            f"covered {dup.covered_at}, {dup.days_ago} days ago"
        )
    selected = ", ".join(m.id for m in memory.moments) or "(none)"
    lines.append(f"Selected moments: {selected}")
    if memory.moment_refusals:
        lines.append("Refused cooldown moments:")
        for refusal in memory.moment_refusals:
            lines.append(f"  - {refusal.moment_id}: {refusal.reason}")
    else:
        lines.append("Refused cooldown moments: (none)")
    exemplar_ids = ", ".join(e.filename for e in memory.exemplars) or "(none)"
    lines.append(f"Loaded exemplar IDs: {exemplar_ids}")
    return Panel("\n".join(lines), title="Memory")


def _prompt_review() -> tuple[str, str, str | None, list[str] | None]:
    allowed = {"approve", "edit", "reject"}
    while True:
        action = typer.prompt("Action [approve/edit/reject]").strip().lower()
        if action in allowed:
            break
    rationale = typer.prompt("Rationale")
    if action == "edit":
        edited_path = Path(typer.prompt("Path to edited draft").strip())
        return action, rationale, edited_path.read_text(encoding="utf-8"), None
    if action == "reject":
        raw_tags = typer.prompt("Failure tags (comma-separated)")
        tags = [part.strip() for part in raw_tags.split(",") if part.strip()]
        return action, rationale, None, tags
    return action, rationale, None, None


def _profile_for_review(run_id: str, profile: str | None, root: Path) -> str:
    if profile is not None:
        return profile
    state_path = root / "runs" / run_id / "state.json"
    if not state_path.is_file():
        raise typer.BadParameter(f"no state.json for run_id={run_id}")
    state = RunState.model_validate_json(state_path.read_text(encoding="utf-8"))
    return state.profile


@app.command("review")
def review_cmd(
    run_id: str,
    profile: Optional[str] = typer.Option(None, "--profile"),
) -> None:
    """Approve, edit, or reject a gate-passed draft."""
    root = _repo_root()
    resolved = _profile_for_review(run_id, profile, root)
    cfg = load_config(profile=resolved, repo_root=root)
    action, rationale, edited_text, failure_tags = _prompt_review()
    apply_review(
        run_id,
        action=action,  # type: ignore[arg-type]
        rationale=rationale,
        runs_dir=root / "runs",
        profile_dir=cfg.profile_dir,
        edited_text=edited_text,
        failure_tags=failure_tags,
        rule_commit_sha=current_rule_commit_sha(root),
        reviewed_at=datetime.now(timezone.utc),
        profile=cfg.profile,
    )
    console.print(f"[bold]{run_id}[/bold] {action}")


@app.command("verify-hash")
def verify_hash_cmd(run_id: str, file_path: Path) -> None:
    """Exit 0 only when the file matches the approval manifest hash."""
    try:
        verify_hash(run_id, file_path, runs_dir=_repo_root() / "runs")
    except HashMismatchError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    console.print("[bold green]hash matches approval manifest[/bold green]")


@app.command("derive")
def derive_cmd(run_id: str) -> None:
    """LinkedIn stub and three hooks from an approved draft."""
    root = _repo_root()
    state = _approved_state(root, run_id)
    pack = generate_derivatives(state.final_draft or "", state.brief, _derive_client(root, run_id))  # type: ignore[arg-type]
    fidelity = check_claim_fidelity(state.final_draft or "", pack)
    payload = {"pack": pack.model_dump(), "fidelity": fidelity.model_dump()}
    out = root / "runs" / run_id / "derivatives.json"
    atomic_write_text(out, json.dumps(payload))
    if fidelity.passed:
        console.print(f"derivatives={out}")
        return
    typer.echo("claim fidelity failed", err=True)
    raise typer.Exit(code=1)


@pack_app.command("show")
def pack_show_cmd(run_id: str) -> None:
    """Show ContentPack summary for a run."""
    root = _repo_root()
    pack = load_pack(run_id, runs_dir=root / "runs")
    if pack is None:
        raise typer.BadParameter(f"no pack for run_id={run_id}")
    console.print(
        f"[bold]{pack.pack_id}[/bold] status={pack.status} "
        f"primary={pack.primary_format} claims={len(pack.claim_set)}"
    )
    for surface in pack.surfaces:
        console.print(
            f"  {surface.format}: {surface.status} "
            f"words={surface.word_count} path={surface.path}"
        )
    console.print(f"cost_usd={pack.costs.total_usd:.4f}")


@pack_app.command("export")
def pack_export_cmd(run_id: str) -> None:
    """Zip the pack/ folder for manual posting."""
    root = _repo_root()
    try:
        zip_path = export_pack_zip(run_id, runs_dir=root / "runs")
    except FileNotFoundError as exc:
        raise typer.BadParameter(str(exc)) from exc
    console.print(f"export={zip_path}")


def _approved_state(root: Path, run_id: str) -> RunState:
    path = root / "runs" / run_id / "state.json"
    if not path.exists():
        raise typer.BadParameter(f"no state.json for run_id={run_id}")
    state = RunState.model_validate_json(path.read_text(encoding="utf-8"))
    if state.status != "APPROVED":
        raise typer.BadParameter("derive requires an APPROVED run")
    if not state.final_draft or state.brief is None:
        raise typer.BadParameter("approved run is missing a draft or brief")
    return state


def _derive_client(root: Path, run_id: str) -> ModelClient:
    load_dotenv()
    state = _approved_state(root, run_id)
    cfg = load_config(profile=state.profile, repo_root=root)
    ledger = TraceLedger(root / "runs" / run_id / "trace.jsonl")
    return ModelClient(cfg, run_id=run_id, ledger=ledger)


def _moment_status_label(moment: MomentItem, as_of: date) -> str:
    if not moment.last_used_at:
        return "[green]AVAILABLE[/green]"
    age_days = (as_of - date.fromisoformat(moment.last_used_at)).days
    if age_days < 0 or age_days >= moment.cooldown_days:
        return "[green]AVAILABLE[/green]"
    remaining = moment.cooldown_days - age_days
    return f"[yellow]ON COOLDOWN ({remaining} days left)[/yellow]"


def _topic_window_status(entry: TopicEntry, as_of: date, window_days: int = 14) -> str:
    days_ago = (as_of - date.fromisoformat(entry.covered_at)).days
    if 0 <= days_ago <= window_days:
        return "[yellow]BLOCKED (<14d)[/yellow]"
    return "[dim]EXPIRED[/dim]"


def _moments_status_table(moments: list[MomentItem], as_of: date) -> Table:
    table = Table(title="Moments & Cooldowns")
    table.add_column("id")
    table.add_column("title")
    table.add_column("use_count", justify="right")
    table.add_column("last_used_at")
    table.add_column("status")
    for moment in moments:
        table.add_row(
            moment.id,
            moment.title,
            str(moment.use_count),
            moment.last_used_at or "—",
            _moment_status_label(moment, as_of),
        )
    return table


def _topics_status_table(topics: list[TopicEntry], as_of: date) -> Table:
    table = Table(title="Covered Topics (14-Day Window)")
    table.add_column("id")
    table.add_column("topic")
    table.add_column("covered_at")
    table.add_column("days_ago", justify="right")
    table.add_column("window_status")
    for entry in topics:
        days_ago = (as_of - date.fromisoformat(entry.covered_at)).days
        table.add_row(
            entry.id,
            entry.topic,
            entry.covered_at,
            str(days_ago),
            _topic_window_status(entry, as_of),
        )
    return table


@memory_app.command("status")
def memory_status_cmd(
    profile: ProfileName = typer.Option("sample", "--profile"),
    as_of: Optional[str] = typer.Option(
        None,
        "--as-of",
        help="Memory as-of date YYYY-MM-DD (default: today UTC)",
    ),
) -> None:
    """Show moment cooldowns and 14-day covered topics."""
    root = _repo_root()
    cfg = load_config(profile=profile, repo_root=root)
    as_of_date = _parse_as_of(as_of) or datetime.now(timezone.utc).date()
    store = MemoryStore(cfg.profile_dir)
    console.print(_moments_status_table(store.list_moments(), as_of_date))
    console.print(_topics_status_table(store.list_topics(), as_of_date))


def _verdict_table(summary: FeedbackSummary) -> Table:
    table = Table(title="Verdict totals")
    table.add_column("Verdict")
    table.add_column("Count", justify="right")
    vc = summary.verdict_counts
    table.add_row("approved", str(vc.approved))
    table.add_row("approved_with_edits", str(vc.approved_with_edits))
    table.add_row("rejected", str(vc.rejected))
    return table


def _failure_tag_table(summary: FeedbackSummary) -> Table:
    table = Table(title="Failure tags")
    table.add_column("Tag")
    table.add_column("Count", justify="right")
    for item in summary.failure_tag_counts:
        table.add_row(item.tag, str(item.count))
    if not summary.failure_tag_counts:
        table.add_row("(none)", "0")
    return table


def _proposals_table(summary: FeedbackSummary) -> Table:
    table = Table(title="Rule proposals")
    table.add_column("Tag")
    table.add_column("Count", justify="right")
    table.add_column("Target")
    table.add_column("Suggested addition")
    for prop in summary.proposals:
        table.add_row(
            prop.failure_tag,
            str(prop.occurrences),
            prop.target,
            prop.suggested_addition,
        )
    if not summary.proposals:
        table.add_row("(none)", "—", "—", "No tags met --min-count")
    return table


def _status_table(summary: TelemetrySummary) -> Table:
    table = Table(title="Status counts")
    table.add_column("status")
    table.add_column("count", justify="right")
    for row in summary.status_counts:
        table.add_row(row.tag, str(row.count))
    if not summary.status_counts:
        table.add_row("(none)", "0")
    return table


def _failure_mode_table(summary: TelemetrySummary) -> Table:
    table = Table(title="Failure modes")
    table.add_column("status")
    table.add_column("count", justify="right")
    for row in summary.failure_modes:
        table.add_row(row.tag, str(row.count))
    if not summary.failure_modes:
        table.add_row("(none)", "0")
    return table


@telemetry_app.command("summary")
def telemetry_summary_cmd(
    profile: Optional[str] = typer.Option(
        None,
        "--profile",
        help="Only include runs whose state.json profile matches",
    ),
    runs_dir: Optional[Path] = typer.Option(
        None,
        "--runs-dir",
        help="Runs directory (default: <repo>/runs)",
    ),
) -> None:
    """Aggregate pass rates, costs, and failure modes across runs."""
    root = _repo_root()
    target_runs = runs_dir if runs_dir is not None else root / "runs"
    summary = summarize_telemetry(target_runs, profile=profile)
    rate = (
        f"{summary.terminal_pass_rate:.1%}"
        if summary.terminal_pass_rate is not None
        else "n/a"
    )
    console.print(
        Panel(
            (
                f"runs_scanned={summary.runs_scanned}  "
                f"profile={summary.profile_filter or '(all)'}  "
                f"terminal_pass_rate={rate}  "
                f"({summary.terminal_passes}/{summary.terminal_runs})  "
                f"budget_usd={summary.total_budget_usd:.4f}  "
                f"trace_usd={summary.total_trace_usd:.4f}  "
                f"silent_cost0={summary.silent_cost_zero_runs}  "
                f"undercounted_calls={summary.undercounted_cost_calls}"
            ),
            title="Telemetry summary",
        )
    )
    console.print(_status_table(summary))
    console.print(_failure_mode_table(summary))
    if summary.silent_cost_zero_run_ids:
        console.print(
            "[yellow]silent cost=0 runs "
            f"(budget>0, traces all $0): {', '.join(summary.silent_cost_zero_run_ids)}"
            "[/yellow]"
        )
    if summary.undercounted_cost_run_ids:
        console.print(
            "[yellow]undercounted cost runs "
            "(ok calls with tokens but $0): "
            f"{', '.join(summary.undercounted_cost_run_ids)}"
            "[/yellow]"
        )
    if summary.hook_performance:
        hooks = Table(title="Hook performance")
        hooks.add_column("surface")
        hooks.add_column("hook")
        hooks.add_column("views", justify="right")
        hooks.add_column("follows/view", justify="right")
        for row in summary.hook_performance[:15]:
            hooks.add_row(
                row.surface,
                row.hook_text[:48],
                str(row.views),
                f"{row.follows_per_view:.4f}",
            )
        console.print(hooks)
    if summary.format_outcome_stats:
        formats = Table(title="Format outcomes")
        formats.add_column("format")
        formats.add_column("accept", justify="right")
        formats.add_column("median views", justify="right")
        formats.add_column("median f/v", justify="right")
        for row in summary.format_outcome_stats:
            rate = (
                f"{row.acceptance_rate:.0%}"
                if row.acceptance_rate is not None
                else "n/a"
            )
            formats.add_row(
                row.format,
                rate,
                f"{row.median_views:.0f}" if row.median_views is not None else "n/a",
                (
                    f"{row.median_follows_per_view:.4f}"
                    if row.median_follows_per_view is not None
                    else "n/a"
                ),
            )
        console.print(formats)


@outcome_app.command("template")
def outcome_template_cmd() -> None:
    """Print a CSV template for agency outcome metrics."""
    console.print(metrics_csv_template(), end="")


@outcome_app.command("add")
def outcome_add_cmd(
    run_id: str = typer.Argument(..., help="Run id under runs/"),
    surface: str = typer.Option(..., "--surface", help="Format/surface name"),
    url: Optional[str] = typer.Option(None, "--url", help="Published URL"),
    published_at: Optional[str] = typer.Option(
        None,
        "--published-at",
        help="ISO date YYYY-MM-DD (default: today UTC)",
    ),
    profile: str = typer.Option("sample", "--profile"),
    runs_dir: Optional[Path] = typer.Option(None, "--runs-dir"),
) -> None:
    """Record that a pack surface was published (manual; no publishing API)."""
    load_dotenv()
    root = _repo_root()
    target = runs_dir if runs_dir is not None else root / "runs"
    when = _parse_as_of(published_at) if published_at else None
    try:
        cfg = load_config(profile=profile, repo_root=root)
        rec = add_outcome(
            run_id,
            runs_dir=target,
            surface=surface,
            published_url=url,
            published_at=when,
            profile_dir=cfg.profile_dir,
        )
    except (OSError, ValueError, OutcomesError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(
        f"[green]recorded[/green] {rec.surface} pack={rec.pack_id} "
        f"at={rec.published_at.isoformat()}"
    )


@outcome_app.command("metrics")
def outcome_metrics_cmd(
    run_id: str = typer.Argument(..., help="Run id under runs/"),
    csv_path: Path = typer.Option(..., "--csv", help="Metrics CSV path"),
    published_at: Optional[str] = typer.Option(None, "--published-at"),
    profile: str = typer.Option("sample", "--profile"),
    runs_dir: Optional[Path] = typer.Option(None, "--runs-dir"),
) -> None:
    """Import day 1/7/14 metrics for published surfaces from CSV."""
    load_dotenv()
    root = _repo_root()
    target = runs_dir if runs_dir is not None else root / "runs"
    when = _parse_as_of(published_at) if published_at else None
    try:
        text = csv_path.read_text(encoding="utf-8")
        cfg = load_config(profile=profile, repo_root=root)
        rows = import_metrics_csv(
            run_id,
            text,
            runs_dir=target,
            published_at=when,
            profile_dir=cfg.profile_dir,
        )
    except (OSError, ValueError, OutcomesError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]imported[/green] {len(rows)} surface outcome(s)")


@outcome_app.command("demo")
def outcome_demo_cmd(
    runs_dir: Optional[Path] = typer.Option(None, "--runs-dir"),
    profile: str = typer.Option("sample", "--profile"),
) -> None:
    """Write a fixture showing pack → outcome → telemetry hook table."""
    load_dotenv()
    root = _repo_root()
    target = runs_dir if runs_dir is not None else root / "runs"
    cfg = load_config(profile=profile, repo_root=root)
    path = write_demo_fixture(target, cfg.profile_dir)
    console.print(f"[green]demo fixture[/green] {path}")
    summary = summarize_telemetry(target, profile=profile)
    if summary.hook_performance:
        row = summary.hook_performance[0]
        console.print(
            f"hook={row.hook_text!r} views={row.views} "
            f"follows/view={row.follows_per_view:.4f}"
        )


@feedback_app.command("summary")
def feedback_summary_cmd(
    profile: Optional[str] = typer.Option(
        None,
        "--profile",
        help="Only include runs whose state.json profile matches",
    ),
    runs_dir: Optional[Path] = typer.Option(
        None,
        "--runs-dir",
        help="Runs directory (default: <repo>/runs)",
    ),
    min_count: int = typer.Option(
        2,
        "--min-count",
        help="Minimum tag occurrences before emitting a RuleProposal",
    ),
    write_proposals_flag: bool = typer.Option(
        False,
        "--write-proposals",
        help="Persist versioned proposals under AGENCY_PRIVATE_DIR/feedback-proposals/",
    ),
) -> None:
    """Aggregate human_feedback.json and propose non-destructive rule patches."""
    load_dotenv()
    root = _repo_root()
    target_runs = runs_dir if runs_dir is not None else root / "runs"
    summary = summarize_feedback(
        target_runs,
        profile=profile,
        min_count=min_count,
    )
    console.print(
        Panel(
            (
                f"runs_scanned={summary.runs_scanned}  "
                f"feedback_files={summary.feedback_files_found}  "
                f"profile={summary.profile_filter or '(all)'}  "
                f"min_count={min_count}"
            ),
            title="Feedback summary",
        )
    )
    console.print(_verdict_table(summary))
    console.print(_failure_tag_table(summary))
    console.print(_proposals_table(summary))
    if write_proposals_flag:
        if not profile or profile == "sample":
            console.print(
                "[red]--write-proposals requires --profile <private-slug>[/red]"
            )
            raise typer.Exit(code=1)
        try:
            private = resolve_private_base(repo_root=root)
            stored = write_proposals(summary, private_dir=private, profile=profile)
        except (ValueError, OSError) as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc
        console.print(
            f"[green]wrote {len(stored)} proposal(s) "
            f"under {private / 'feedback-proposals'}[/green]"
        )
        for item in stored:
            console.print(f"  {item.proposal_id} → {item.target}")


@feedback_app.command("apply")
def feedback_apply_cmd(
    proposal_id: str = typer.Argument(..., help="Proposal id from feedback-proposals/"),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Apply without interactive confirm (still requires this flag)",
    ),
) -> None:
    """Apply a stored proposal to private brand/gatekeeper with backup + confirm."""
    load_dotenv()
    root = _repo_root()
    try:
        private = resolve_private_base(repo_root=root)
        if not yes:
            console.print(
                "[yellow]Refusing without --yes. "
                "Review the proposal JSON, then re-run with --yes.[/yellow]"
            )
            raise typer.Exit(code=1)
        result = apply_proposal(
            proposal_id,
            private_dir=private,
            repo_root=root,
            confirm=True,
        )
    except (ValueError, OSError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]applied {result.proposal_id}[/green]")
    if result.target_path:
        console.print(f"target={result.target_path}")
    if result.backup_path:
        console.print(f"backup={result.backup_path}")
    if result.unified_diff.strip():
        console.print(Panel(result.unified_diff, title="diff"))


@profile_app.command("init")
def profile_init_cmd(
    slug: str = typer.Option(..., "--slug", help="Safe profile id (A-Za-z0-9_-)"),
    display_name: str = typer.Option(..., "--display-name"),
    persona: str = typer.Option(..., "--persona", help="Short persona summary"),
    audience: str = typer.Option(..., "--audience"),
    tone_style: str = typer.Option("calm_practical", "--tone-style"),
    word_min: int = typer.Option(80, "--word-min"),
    word_max: int = typer.Option(140, "--word-max"),
    overwrite: bool = typer.Option(False, "--overwrite"),
    from_exemplars: Optional[Path] = typer.Option(
        None,
        "--from-exemplars",
        help="Dir with 3–5 of your past posts (.md/.txt) for voice scaffolding",
        exists=True,
        file_okay=False,
        dir_okay=True,
        readable=True,
    ),
    draft_lists: bool = typer.Option(
        False,
        "--draft-lists",
        help="Optional cheap-model draft of banned/prefer (marked for human edit)",
    ),
) -> None:
    """Scaffold a private profile under AGENCY_PRIVATE_DIR/profiles/<slug>."""
    load_dotenv()
    root = _repo_root()
    client = None
    if draft_lists:
        cfg = load_config(profile="sample", repo_root=root)
        client = ModelClient(cfg, run_id="onboard_draft")
    try:
        spec = ProfileSpec(
            slug=slug,
            display_name=display_name,
            persona_summary=persona,
            audience=audience,
            tone_style=tone_style,  # type: ignore[arg-type]
            word_min=word_min,
            word_max=word_max,
            overwrite=overwrite,
        )
        dest = scaffold_profile(
            spec,
            repo_root=root,
            exemplars_dir=from_exemplars,
            draft_lists=draft_lists,
            client=client,
        )
    except (ValueError, OSError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    console.print(f"[green]Created profile {slug}[/green] at {dest}")
    if from_exemplars is not None:
        console.print(
            "[dim]Exemplars installed under rules/exemplars/walking_reel/ — "
            "edit brand.md before first real run.[/dim]"
        )


if __name__ == "__main__":
    app()
