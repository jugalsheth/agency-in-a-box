"""Zero-key demo: full pack pipeline offline at $0.00 (Slice H money test)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from api.deps import get_config_path, get_repo_root, get_runs_dir
from api.main import app as api_app
from src.cli import app as cli_app
from src.demo import ensure_demo_fixtures, refresh_catalog, run_demo
from src.formats import CORE_FORMATS
from src.pack import load_pack

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _strip_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("api.main.load_dotenv", lambda: None)


def test_demo_e2e_offline_zero_cost(tmp_path: Path) -> None:
    refresh_catalog(REPO)
    runs = tmp_path / "runs"
    runs.mkdir()
    result = run_demo(repo_root=REPO, runs_dir=runs, formats=list(CORE_FORMATS))
    assert "DEMO" in str(result["banner"])
    assert result["status"] == "PASSED_GATE"
    assert float(result["budget_usd"]) == 0.0
    assert float(result["trace_usd"]) == 0.0
    pack = load_pack("run_demo", runs_dir=runs)
    assert pack is not None
    assert pack.status == "complete"
    assert {s.format for s in pack.surfaces} == set(CORE_FORMATS)
    assert all(s.status == "ok" for s in pack.surfaces)
    assert result["export_zip"] and Path(str(result["export_zip"])).is_file()
    # Trace must exist and sum to $0 with no network/model spend markers.
    trace = runs / "run_demo" / "trace.jsonl"
    assert trace.is_file()
    total = 0.0
    for line in trace.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        # Research cache stubs may log model="none"; LLM calls use demo/replay.
        assert row["model"] in {"demo/replay", "none"}
        total += float(row["usd_cost"])
    assert total == 0.0
    assert any(
        json.loads(line)["model"] == "demo/replay"
        for line in trace.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )


def test_demo_catalog_has_required_roles() -> None:
    path = ensure_demo_fixtures(REPO)
    data = json.loads(path.read_text(encoding="utf-8"))
    roles = set(data["by_role"])
    required = {
        "curator",
        "drafter",
        "gate_tier1",
        "gate_judge",
        "derivatives:DerivativePack",
        "derivatives:SurfaceDraft",
    }
    assert required.issubset(roles)


def test_cli_agency_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    refresh_catalog(REPO)
    runs = tmp_path / "runs"
    runs.mkdir()
    monkeypatch.setattr("src.cli._repo_root", lambda: REPO)

    import src.demo as demo_mod

    real = demo_mod.run_demo

    def _isolated(**kwargs: object):
        kwargs = dict(kwargs)
        kwargs["runs_dir"] = runs
        return real(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(demo_mod, "run_demo", _isolated)
    result = CliRunner().invoke(cli_app, ["demo"])
    assert result.exit_code == 0, result.stdout + result.stderr
    assert "DEMO" in result.stdout
    assert "budget_usd=0.00" in result.stdout


def test_api_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    refresh_catalog(REPO)
    root = tmp_path / "repo"
    root.mkdir()
    # Point API at real repo for fixtures + sample profile, isolated runs dir.
    runs = tmp_path / "runs"
    runs.mkdir()
    monkeypatch.setenv("AGENCY_PRIVATE_DIR", str(tmp_path / "private"))
    api_app.dependency_overrides[get_repo_root] = lambda: REPO
    api_app.dependency_overrides[get_runs_dir] = lambda: runs
    api_app.dependency_overrides[get_config_path] = lambda: REPO / "config.yaml"
    client = TestClient(api_app)
    try:
        resp = client.post("/demo")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "PASSED_GATE"
        assert body["pack_status"] == "complete"
        assert body["budget_usd"] == 0.0
        assert body["trace_usd"] == 0.0
        assert "DEMO" in body["banner"]
        assert set(body["surfaces"]) == set(CORE_FORMATS)
    finally:
        api_app.dependency_overrides.clear()
        os.environ.pop("AGENCY_PRIVATE_DIR", None)
