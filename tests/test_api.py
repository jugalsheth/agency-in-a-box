"""API contract tests (Task 3, RED until api/ exists in Task 4).

Assumed shapes Task 4 must match:
- DI providers in ``api.deps``: ``get_repo_root``, ``get_runs_dir``, ``get_config_path``
  (each overridable via ``app.dependency_overrides``).
- ``api.main`` exposes ``app``, ``AgencyLoop`` (from src.loop) and
  ``current_rule_commit_sha`` (from src.publish_check) as module attributes.
- GET /config -> {profile, roles, budgets, profiles: [str]}
- PATCH /config/roles body {"roles": {role: {model?, reasoning_effort?}}} -> 200 config
- POST /runs body {"prompt", "profile"="sample", "force"=false, "as_of"=null}
  -> 202 {"run_id", "status"}
- GET /runs -> [{"run_id", "status", "profile", ...}]
- GET /runs/{id} -> {"state", "trace": [...], "feedback": obj|null,
                     "draft_diff": str, "final_draft": str|null}
- POST /runs/{id}/review body {"action", "rationale", "edited_text"?, "failure_tags"?}
  (no SHA from client) -> 200 HumanFeedback
- DELETE /runs/{id} -> 204 (409 if in-flight; drops topic rows for run_id)
- GET /memory/{profile}?as_of= -> {"moments": [{..., "status"}],
                                   "topics": [{..., "window_status"}]}
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from api.deps import get_config_path, get_repo_root, get_runs_dir
from api.main import app
from src.loop import AgencyLoop
from src.schemas import (
    DraftAttempt,
    GateSummary,
    HumanFeedback,
    RunState,
    Tier0Result,
)
from src.trace import TraceRecord

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"
SHA = "c" * 40
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


class Env:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.runs = root / "runs"
        self.config = root / "config.yaml"
        self.profile = root / "examples" / "sample-creator"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    root = tmp_path / "repo"
    root.mkdir()
    e = Env(root)
    shutil.copytree(SAMPLE, e.profile)
    shutil.copy(REPO / "config.yaml", e.config)
    e.runs.mkdir()
    private = tmp_path / "private-agency"
    acme = private / "profiles" / "acme"
    acme.mkdir(parents=True)
    # Complete private profile (required files) vs empty shell.
    for rel in (
        "rules/brand.md",
        "rules/gatekeeper.md",
        "rules/formats/walking_reel.md",
        "state/moments.json",
        "state/topics.json",
        "state/hooks.json",
    ):
        path = acme / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("ok\n", encoding="utf-8")
    (acme / "profile.yaml").write_text(
        "slug: acme\nformats_enabled:\n  - walking_reel\n",
        encoding="utf-8",
    )
    (private / "profiles" / "empty-shell").mkdir(parents=True)
    monkeypatch.setenv("AGENCY_PRIVATE_DIR", str(private))
    monkeypatch.setattr("api.main.current_rule_commit_sha", lambda _root: SHA)
    app.dependency_overrides[get_repo_root] = lambda: e.root
    app.dependency_overrides[get_runs_dir] = lambda: e.runs
    app.dependency_overrides[get_config_path] = lambda: e.config
    yield e
    app.dependency_overrides.clear()


@pytest.fixture
def client(env: Env) -> TestClient:
    return TestClient(app)


def _state(
    run_id: str,
    *,
    status: str = "PASSED_GATE",
    draft: str | None = "final line",
    attempts: list[DraftAttempt] | None = None,
) -> RunState:
    return RunState(
        run_id=run_id,
        profile="sample",
        status=status,  # type: ignore[arg-type]
        created_at=NOW,
        updated_at=NOW,
        raw_prompt="why easy walks",
        attempts=attempts or [],
        final_draft=draft,
    )


def _write_state(runs: Path, state: RunState) -> Path:
    run_dir = runs / state.run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(state.model_dump_json(), encoding="utf-8")
    return run_dir


def _attempt(text: str) -> DraftAttempt:
    gate = GateSummary(
        round_num=1,
        tier0=Tier0Result(passed=True, word_count=2),
        passed=True,
    )
    return DraftAttempt(round_num=1, text=text, gate=gate)


def _mock_start(
    monkeypatch: pytest.MonkeyPatch, runs: Path, *, status: str = "PASSED_GATE"
) -> None:
    def fake_start(
        self: AgencyLoop,
        raw_prompt: str,
        *,
        run_id: str | None = None,
        as_of: date | None = None,
        force: bool = False,
        urls: list[str] | None = None,
        text_blobs: list[str] | None = None,
        build_pack: bool = False,
        formats: list[str] | None = None,
        quality: str = "standard",
    ) -> RunState:
        state = _state(run_id or "run_mock", status=status, draft="mock draft")
        state.raw_prompt = raw_prompt
        _write_state(runs, state)
        fake_start.last_urls = list(urls or [])  # type: ignore[attr-defined]
        fake_start.last_text_blobs = list(text_blobs or [])  # type: ignore[attr-defined]
        fake_start.last_build_pack = build_pack  # type: ignore[attr-defined]
        fake_start.last_formats = list(formats) if formats else None  # type: ignore[attr-defined]
        fake_start.last_quality = quality  # type: ignore[attr-defined]
        return state

    fake_start.last_urls = []  # type: ignore[attr-defined]
    fake_start.last_text_blobs = []  # type: ignore[attr-defined]
    fake_start.last_build_pack = False  # type: ignore[attr-defined]
    fake_start.last_formats = None  # type: ignore[attr-defined]
    fake_start.last_quality = "standard"  # type: ignore[attr-defined]
    monkeypatch.setattr(AgencyLoop, "start", fake_start)
    return None


def _create(client: TestClient) -> str:
    resp = client.post("/runs", json={"prompt": "why easy walks", "profile": "sample"})
    assert resp.status_code == 202, resp.text
    return resp.json()["run_id"]


def test_health(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_get_config(client: TestClient) -> None:
    resp = client.get("/config", params={"profile": "sample"})
    assert resp.status_code == 200
    body = resp.json()
    assert {"curator", "drafter", "gate_judge"} <= set(body["roles"])
    assert body["roles"]["drafter"]["model"].startswith("gemini/")
    assert body["budgets"]["max_rounds"] == 3
    assert "sample" in body["profiles"]
    assert "acme" in body["profiles"]
    assert "empty-shell" not in body["profiles"]


def test_list_profiles_skips_incomplete_private_dirs(client: TestClient) -> None:
    resp = client.get("/config", params={"profile": "sample"})
    assert resp.status_code == 200
    profiles = resp.json()["profiles"]
    assert profiles[0] == "sample"
    assert "acme" in profiles
    assert "empty-shell" not in profiles


def test_patch_roles_ok(client: TestClient, env: Env) -> None:
    shared_before = env.config.read_bytes()
    resp = client.patch(
        "/config/roles",
        params={"profile": "sample"},
        json={"roles": {"drafter": {"reasoning_effort": "high"}}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["roles"]["drafter"]["reasoning_effort"] == "high"
    assert env.config.read_bytes() == shared_before
    overlay = env.profile / "roles.overlay.yaml"
    assert overlay.is_file()
    assert "reasoning_effort: high" in overlay.read_text(encoding="utf-8")
    again = client.get("/config", params={"profile": "sample"}).json()
    assert again["roles"]["drafter"]["reasoning_effort"] == "high"


def test_patch_roles_private_does_not_leak_to_sample(client: TestClient, env: Env) -> None:
    private = Path(os.environ["AGENCY_PRIVATE_DIR"])
    acme = private / "profiles" / "acme"
    shared_before = env.config.read_bytes()
    resp = client.patch(
        "/config/roles",
        params={"profile": "acme"},
        json={"roles": {"drafter": {"reasoning_effort": "high"}}},
    )
    assert resp.status_code == 200, resp.text
    assert env.config.read_bytes() == shared_before
    assert (acme / "roles.overlay.yaml").is_file()
    base_effort = yaml.safe_load(env.config.read_text(encoding="utf-8"))["roles"][
        "drafter"
    ]["reasoning_effort"]
    sample = client.get("/config", params={"profile": "sample"}).json()
    assert sample["roles"]["drafter"]["reasoning_effort"] == base_effort
    assert resp.json()["roles"]["drafter"]["reasoning_effort"] == "high"


def test_patch_roles_cross_family_400(client: TestClient, env: Env) -> None:
    before = env.config.read_bytes()
    resp = client.patch(
        "/config/roles",
        params={"profile": "sample"},
        json={"roles": {"drafter": {"model": "groq/openai/gpt-oss-20b"}}},
    )
    assert resp.status_code == 400
    assert env.config.read_bytes() == before


def test_create_run_returns_202(
    client: TestClient, env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_start(monkeypatch, env.runs)
    resp = client.post("/runs", json={"prompt": "why easy walks", "profile": "sample"})
    assert resp.status_code == 202
    body = resp.json()
    assert body["run_id"].startswith("run_")
    assert isinstance(body["status"], str)


def test_create_run_passes_urls_and_text_sources(
    client: TestClient, env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_start(monkeypatch, env.runs)
    resp = client.post(
        "/runs",
        json={
            "prompt": "why easy walks",
            "profile": "sample",
            "urls": ["https://example.com/a"],
            "text_sources": ["pasted notes"],
        },
    )
    assert resp.status_code == 202
    start_fn = AgencyLoop.start
    assert getattr(start_fn, "last_urls", None) == ["https://example.com/a"]
    assert getattr(start_fn, "last_text_blobs", None) == ["pasted notes"]


def test_create_run_passes_formats_and_quality(
    client: TestClient, env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_start(monkeypatch, env.runs)
    resp = client.post(
        "/runs",
        json={
            "prompt": "why easy walks",
            "profile": "sample",
            "formats": ["linkedin_post", "walking_reel"],
            "quality": "premium",
            "build_pack": True,
        },
    )
    assert resp.status_code == 202
    start_fn = AgencyLoop.start
    assert getattr(start_fn, "last_formats", None) == [
        "linkedin_post",
        "walking_reel",
    ]
    assert getattr(start_fn, "last_quality", None) == "premium"
    assert getattr(start_fn, "last_build_pack", None) is True


def test_create_run_background_writes_state(
    client: TestClient, env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_start(monkeypatch, env.runs, status="PASSED_GATE")
    run_id = _create(client)
    resp = client.get(f"/runs/{run_id}")
    assert resp.status_code == 200
    state = resp.json()["state"]
    assert state["run_id"] == run_id
    assert state["status"] == "PASSED_GATE"
    assert state["final_draft"] == "mock draft"


def test_background_exception_sets_failed_internal(
    client: TestClient, env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: AgencyLoop, raw_prompt: str, **kwargs: object) -> RunState:
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(AgencyLoop, "start", boom)
    run_id = _create(client)
    resp = client.get(f"/runs/{run_id}")
    assert resp.status_code == 200
    state = resp.json()["state"]
    assert state["status"] == "FAILED_INTERNAL"
    assert "provider exploded" in (state["termination_reason"] or "")


def test_list_runs(client: TestClient, env: Env) -> None:
    _write_state(env.runs, _state("run_a", status="PASSED_GATE"))
    _write_state(env.runs, _state("run_b", status="FAILED_BUDGET", draft=None))
    resp = client.get("/runs")
    assert resp.status_code == 200
    by_id = {row["run_id"]: row for row in resp.json()}
    assert by_id["run_a"]["status"] == "PASSED_GATE"
    assert by_id["run_b"]["status"] == "FAILED_BUDGET"
    assert by_id["run_a"]["profile"] == "sample"


def test_get_run_includes_trace_feedback_diff(client: TestClient, env: Env) -> None:
    state = _state(
        "run_full",
        draft="alpha gamma",
        attempts=[_attempt("alpha beta")],
    )
    run_dir = _write_state(env.runs, state)
    record = TraceRecord(
        timestamp="2026-12-04T12:00:00Z",
        run_id="run_full",
        step="draft",
        role="drafter",
        model="gemini/x",
        reasoning_effort="low",
        input_tokens=10,
        cached_tokens=0,
        thinking_tokens=0,
        output_tokens=5,
        usd_cost=0.001,
        latency_ms=120,
        ok=True,
    )
    (run_dir / "trace.jsonl").write_text(record.model_dump_json() + "\n", encoding="utf-8")
    feedback = HumanFeedback(
        run_id="run_full",
        verdict="approved_with_edits",
        failure_tags=[],
        rationale="tightened",
        unified_diff="-a\n+b",
        reviewed_at=NOW,
    )
    (run_dir / "human_feedback.json").write_text(feedback.model_dump_json(), encoding="utf-8")

    resp = client.get("/runs/run_full")
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"]["run_id"] == "run_full"
    assert body["trace"][0]["step"] == "draft"
    assert body["feedback"]["verdict"] == "approved_with_edits"
    assert "alpha beta" not in body["final_draft"]
    assert body["final_draft"] == "alpha gamma"
    assert "-alpha beta" in body["draft_diff"]
    assert "+alpha gamma" in body["draft_diff"]


def test_review_approve(client: TestClient, env: Env) -> None:
    _write_state(env.runs, _state("run_rev", draft="alpha beta"))
    resp = client.post(
        "/runs/run_rev/review",
        json={"action": "approve", "rationale": "ship it"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["verdict"] == "approved"
    saved = RunState.model_validate_json(
        (env.runs / "run_rev" / "state.json").read_text(encoding="utf-8")
    )
    assert saved.status == "APPROVED"
    manifest = json.loads(
        (env.runs / "run_rev" / "approval_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["rule_commit_sha"] == SHA
    assert (env.runs / "run_rev" / "human_feedback.json").exists()


def test_review_rejects_non_passed(client: TestClient, env: Env) -> None:
    _write_state(env.runs, _state("run_drafting", status="DRAFTING"))
    resp = client.post(
        "/runs/run_drafting/review",
        json={"action": "approve", "rationale": "ship it"},
    )
    assert resp.status_code == 400
    assert not (env.runs / "run_drafting" / "human_feedback.json").exists()


def test_delete_run_removes_dir_and_topic(client: TestClient, env: Env) -> None:
    _write_state(env.runs, _state("run_del", status="APPROVED", draft="gone"))
    topics_path = env.profile / "state" / "topics.json"
    topics = json.loads(topics_path.read_text(encoding="utf-8"))
    topics.append(
        {
            "id": "T_DEL",
            "topic": "easy walks habit",
            "keywords": ["walks", "habit"],
            "covered_at": "2026-12-01",
            "run_id": "run_del",
        }
    )
    topics_path.write_text(json.dumps(topics, indent=2) + "\n", encoding="utf-8")

    resp = client.delete("/runs/run_del")
    assert resp.status_code == 204, resp.text
    assert not (env.runs / "run_del").exists()
    remaining = json.loads(topics_path.read_text(encoding="utf-8"))
    assert all(t["run_id"] != "run_del" for t in remaining)
    assert any(t["id"] == "T1" for t in remaining)


def test_delete_run_404(client: TestClient) -> None:
    resp = client.delete("/runs/run_missing")
    assert resp.status_code == 404


def test_delete_run_409_while_in_flight(client: TestClient, env: Env) -> None:
    _write_state(env.runs, _state("run_busy", status="DRAFTING"))
    resp = client.delete("/runs/run_busy")
    assert resp.status_code == 409
    assert (env.runs / "run_busy" / "state.json").exists()


def test_memory_profile(client: TestClient) -> None:
    resp = client.get("/memory/sample", params={"as_of": "2026-04-05"})
    assert resp.status_code == 200
    body = resp.json()
    moments = {m["id"]: m for m in body["moments"]}
    assert moments["M1"]["status"] == "ON COOLDOWN (3 days left)"
    assert moments["M2"]["status"] == "AVAILABLE"
    topics = {t["id"]: t for t in body["topics"]}
    assert topics["T1"]["window_status"] == "BLOCKED (<14d)"
    assert topics["T2"]["window_status"] == "EXPIRED"


def test_config_includes_formats_enabled(client: TestClient) -> None:
    resp = client.get("/config", params={"profile": "sample"})
    assert resp.status_code == 200
    body = resp.json()
    assert "formats_enabled" in body
    assert "linkedin_post" in body["formats_enabled"]


def test_get_pack_and_export(client: TestClient, env: Env) -> None:
    from src.schemas import (
        ContentPack,
        PackCosts,
        SurfaceAsset,
    )

    run_id = "run_pack_api"
    _write_state(env.runs, _state(run_id, status="PASSED_GATE"))
    pack_dir = env.runs / run_id / "pack"
    pack_dir.mkdir(parents=True)
    (pack_dir / "reel_script.txt").write_text("Hook line.\n", encoding="utf-8")
    (pack_dir / "linkedin_post.txt").write_text("Post body.\n", encoding="utf-8")
    pack = ContentPack(
        pack_id=f"pack_{run_id}",
        run_id=run_id,
        profile="sample",
        surfaces=[
            SurfaceAsset(
                format="walking_reel",
                path="pack/reel_script.txt",
                sha256="a" * 64,
                word_count=2,
                status="ok",
            ),
            SurfaceAsset(
                format="linkedin_post",
                path="pack/linkedin_post.txt",
                sha256="b" * 64,
                word_count=2,
                status="failed",
                error="tier0",
            ),
        ],
        costs=PackCosts(total_usd=0.01, by_surface=["walking_reel:ok"]),
        status="partial",
    )
    (pack_dir / "pack.json").write_text(pack.model_dump_json(), encoding="utf-8")

    missing = client.get("/runs/run_missing/pack")
    assert missing.status_code == 404

    resp = client.get(f"/runs/{run_id}/pack")
    assert resp.status_code == 200
    body = resp.json()
    assert body["pack_id"] == f"pack_{run_id}"
    assert body["surfaces"][0]["text"].startswith("Hook")
    assert body["surfaces"][1]["status"] == "failed"

    export = client.get(
        f"/runs/{run_id}/pack/export",
        params=[("exclude", "linkedin_post")],
    )
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("application/zip")
    assert (env.runs / run_id / "export" / "exported.json").is_file()

    listed = client.get("/runs").json()
    row = next(r for r in listed if r["run_id"] == run_id)
    assert row["exported"] is True


def test_get_run_includes_approval_and_exported_flags(
    client: TestClient, env: Env
) -> None:
    run_id = "run_flags"
    _write_state(env.runs, _state(run_id, status="APPROVED"))
    resp = client.get(f"/runs/{run_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["approval"] is None
    assert body["exported"] is False


def test_outcomes_api_round_trip(client: TestClient, env: Env) -> None:
    run_id = "run_out_api"
    _write_state(env.runs, _state(run_id, status="APPROVED"))
    empty = client.get(f"/runs/{run_id}/outcomes")
    assert empty.status_code == 200
    assert empty.json()["outcomes"] == []
    created = client.post(
        f"/runs/{run_id}/outcomes",
        json={
            "surface": "walking_reel",
            "published_url": "https://example.com/x",
            "published_at": "2026-12-01",
            "hook_text": "Try this walk rule",
            "metrics": [{"day_offset": 7, "views": 100, "follows_gained": 2}],
            "profile": "sample",
        },
    )
    assert created.status_code == 200, created.text
    rows = created.json()["outcomes"]
    assert len(rows) == 1
    assert rows[0]["surface"] == "walking_reel"
    assert rows[0]["metrics"][0]["views"] == 100
