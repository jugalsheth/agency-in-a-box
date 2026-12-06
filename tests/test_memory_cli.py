from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from src.cli import app

REPO_ROOT = Path(__file__).resolve().parents[1]
AS_OF = "2026-04-05"


def test_memory_status_help_exists() -> None:
    import re

    result = CliRunner().invoke(
        app,
        ["memory", "status", "--help"],
        env={"COLUMNS": "120", "TERM": "dumb"},
    )
    assert result.exit_code == 0
    help_text = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout or "")
    assert "--profile" in help_text
    assert "--as-of" in help_text


def test_memory_status_renders_moments_and_topics(monkeypatch) -> None:
    monkeypatch.setattr("src.cli._repo_root", lambda: REPO_ROOT)
    result = CliRunner().invoke(
        app, ["memory", "status", "--profile", "sample", "--as-of", AS_OF]
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    out = result.stdout
    assert "Moments" in out and "Cooldown" in out
    assert "Covered Topics" in out or "14-Day" in out
    assert "M1" in out and "ON COOLDOWN" in out and "3 days" in out
    assert "M2" in out and "AVAILABLE" in out
    assert "T1" in out and "BLOCKED" in out
    assert "T2" in out and "EXPIRED" in out


def test_memory_status_does_not_mutate_sample_state(monkeypatch) -> None:
    state_dir = REPO_ROOT / "examples" / "sample-creator" / "state"
    before = {p.name: p.read_bytes() for p in sorted(state_dir.glob("*.json"))}
    monkeypatch.setattr("src.cli._repo_root", lambda: REPO_ROOT)
    CliRunner().invoke(app, ["memory", "status", "--profile", "sample", "--as-of", AS_OF])
    after = {p.name: p.read_bytes() for p in sorted(state_dir.glob("*.json"))}
    assert before == after


def test_memory_status_rejects_bad_as_of(monkeypatch) -> None:
    monkeypatch.setattr("src.cli._repo_root", lambda: REPO_ROOT)
    result = CliRunner().invoke(
        app, ["memory", "status", "--profile", "sample", "--as-of", "04-05-2026"]
    )
    assert result.exit_code != 0
