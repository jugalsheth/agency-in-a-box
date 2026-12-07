"""Onboarding / profile scaffold contracts (RED until src/profile_init + API exist)."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from api.deps import get_config_path, get_repo_root, get_runs_dir
from api.main import app

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"

REQUIRED_RELATIVE = (
    "rules/brand.md",
    "rules/gatekeeper.md",
    "rules/formats/walking_reel.md",
    "state/moments.json",
    "state/topics.json",
    "state/hooks.json",
    "profile.yaml",
)


class Env:
    def __init__(self, root: Path, private: Path) -> None:
        self.root = root
        self.runs = root / "runs"
        self.config = root / "config.yaml"
        self.profile = root / "examples" / "sample-creator"
        self.private = private


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    root = tmp_path / "repo"
    root.mkdir()
    private = tmp_path / "private-agency"
    private.mkdir()
    e = Env(root, private)
    shutil.copytree(SAMPLE, e.profile)
    # Ensure sample tree is discoverable relative to repo_root for scaffolding.
    examples = root / "examples"
    if not (examples / "sample-creator").exists():
        examples.mkdir(parents=True, exist_ok=True)
        if not e.profile.exists():
            shutil.copytree(SAMPLE, e.profile)
    shutil.copy(REPO / "config.yaml", e.config)
    e.runs.mkdir()
    monkeypatch.setenv("AGENCY_PRIVATE_DIR", str(private))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    # Prevent api.main load_dotenv() from re-hydrating secrets from a local .env.
    monkeypatch.setattr("api.main.load_dotenv", lambda: None)
    app.dependency_overrides[get_repo_root] = lambda: e.root
    app.dependency_overrides[get_runs_dir] = lambda: e.runs
    app.dependency_overrides[get_config_path] = lambda: e.config
    yield e
    app.dependency_overrides.clear()


@pytest.fixture
def client(env: Env) -> TestClient:
    return TestClient(app)


def _spec(**overrides: object):
    from src.profile_init import ProfileSpec

    base = {
        "slug": "acme-fit",
        "display_name": "Acme Fit",
        "persona_summary": "Calm neighborhood coach who keeps advice concrete.",
        "audience": "Busy adults who walk for fitness",
        "tone_style": "calm_practical",
        "word_min": 80,
        "word_max": 140,
        "judge_threshold": 24,
        "banned_phrases": ["game changer", "crushing it"],
        "starter_moments": [
            {
                "id": "M1",
                "title": "Dawn trail loop",
                "summary": "Counts bridges instead of minutes.",
                "tags": ["dawn", "bridges"],
            }
        ],
        "overwrite": False,
    }
    base.update(overrides)
    return ProfileSpec.model_validate(base)


def test_scaffold_creates_required_tree(env: Env) -> None:
    from src.profile_init import scaffold_profile

    dest = scaffold_profile(
        _spec(),
        base_dir=env.private,
        repo_root=env.root,
    )
    assert dest == (env.private / "profiles" / "acme-fit").resolve()
    for rel in REQUIRED_RELATIVE:
        assert (dest / rel).is_file(), rel
    brand = (dest / "rules" / "brand.md").read_text(encoding="utf-8")
    assert "Acme Fit" in brand
    assert "game changer" in brand
    moments = json.loads((dest / "state" / "moments.json").read_text(encoding="utf-8"))
    assert moments[0]["id"] == "M1"
    assert moments[0]["title"] == "Dawn trail loop"
    hooks = json.loads((dest / "state" / "hooks.json").read_text(encoding="utf-8"))
    assert isinstance(hooks, list)


def test_scaffold_rejects_traversal_and_sample(env: Env) -> None:
    from src.profile_init import scaffold_profile

    with pytest.raises(ValueError, match="slug"):
        scaffold_profile(_spec(slug="../evil"), base_dir=env.private, repo_root=env.root)
    with pytest.raises(ValueError, match="sample"):
        scaffold_profile(_spec(slug="sample"), base_dir=env.private, repo_root=env.root)


def test_scaffold_refuses_overwrite_without_flag(env: Env) -> None:
    from src.profile_init import scaffold_profile

    scaffold_profile(_spec(), base_dir=env.private, repo_root=env.root)
    with pytest.raises(ValueError, match="exists"):
        scaffold_profile(_spec(), base_dir=env.private, repo_root=env.root)
    dest = scaffold_profile(
        _spec(overwrite=True),
        base_dir=env.private,
        repo_root=env.root,
    )
    assert dest.is_dir()


def test_scaffold_rejects_missing_and_in_repo_private_dir(
    env: Env, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from src.profile_init import resolve_private_base, scaffold_profile

    monkeypatch.delenv("AGENCY_PRIVATE_DIR", raising=False)
    with pytest.raises(ValueError, match="AGENCY_PRIVATE_DIR"):
        resolve_private_base(repo_root=env.root, environ=os.environ)

    inside = env.root / "private-inside"
    inside.mkdir()
    with pytest.raises(ValueError, match="inside"):
        resolve_private_base(
            repo_root=env.root,
            environ={"AGENCY_PRIVATE_DIR": str(inside)},
        )

    with pytest.raises(ValueError, match="AGENCY_PRIVATE_DIR"):
        scaffold_profile(
            _spec(),
            base_dir=None,
            repo_root=env.root,
            environ={},
        )


def test_get_onboarding_spec_shape(client: TestClient, env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini")
    resp = client.get("/onboarding/spec")
    assert resp.status_code == 200
    body = resp.json()
    assert "fields" in body
    assert "tone_presets" in body
    assert "defaults" in body
    readiness = body["readiness"]
    assert readiness["gemini_configured"] is True
    assert readiness["groq_or_openrouter_configured"] is False
    assert readiness["private_dir_set"] is True
    assert readiness["private_dir_ok"] is True
    assert readiness["sample_ready"] is True
    assert "sample" in readiness["existing_profiles"]
    assert readiness["suggested_next_step"] in {
        "run_sample",
        "create_profile",
        "set_private_dir",
        "set_api_keys",
        "ready",
    }


def test_post_profiles_init_success(client: TestClient, env: Env) -> None:
    resp = client.post(
        "/profiles/init",
        json={
            "slug": "northstar",
            "display_name": "Northstar Coaching",
            "persona_summary": "Practical coach for busy parents.",
            "audience": "Parents who walk before school drop-off",
            "tone_style": "calm_practical",
            "banned_phrases": ["hustle harder"],
            "starter_moments": [
                {
                    "id": "M1",
                    "title": "Sidewalk laps",
                    "summary": "Ten minutes around the block.",
                    "tags": ["sidewalk"],
                }
            ],
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["slug"] == "northstar"
    dest = env.private / "profiles" / "northstar"
    assert (dest / "state" / "hooks.json").is_file()
    assert (dest / "rules" / "brand.md").is_file()


def test_post_profiles_init_missing_private_dir(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENCY_PRIVATE_DIR", raising=False)
    resp = client.post(
        "/profiles/init",
        json={
            "slug": "orphan",
            "display_name": "Orphan",
            "persona_summary": "x",
            "audience": "y",
            "tone_style": "calm_practical",
        },
    )
    assert resp.status_code == 400
    assert "AGENCY_PRIVATE_DIR" in resp.json()["detail"]


def test_cli_profile_init(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.cli import app as cli_app

    monkeypatch.setattr("src.cli._repo_root", lambda: env.root)
    # Point scaffold at real sample templates via copying into env.root already done.
    # Also need the real sample under env.root — fixture copied it.
    result = CliRunner().invoke(
        cli_app,
        [
            "profile",
            "init",
            "--slug",
            "cli-brand",
            "--display-name",
            "CLI Brand",
            "--persona",
            "A short persona",
            "--audience",
            "Builders",
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    dest = env.private / "profiles" / "cli-brand"
    assert (dest / "profile.yaml").is_file()
    assert "cli-brand" in result.stdout


def test_scaffold_from_exemplars_dir(env: Env, tmp_path: Path) -> None:
    from src.profile_init import scaffold_profile

    posts = tmp_path / "posts"
    posts.mkdir()
    for i, body in enumerate(
        [
            "Start at the steps. Walk one quiet block.",
            "Keep a pace where talking feels easy.",
            "Name the loop. Repeat it tomorrow.",
        ],
        start=1,
    ):
        (posts / f"post-{i}.md").write_text(body + "\n", encoding="utf-8")

    dest = scaffold_profile(
        _spec(slug="voice-brand", banned_phrases=[]),
        base_dir=env.private,
        repo_root=env.root,
        exemplars_dir=posts,
    )
    brand = (dest / "rules" / "brand.md").read_text(encoding="utf-8")
    assert "Voice notes" in brand
    assert "Start at the steps" in brand
    exemplars = list((dest / "rules" / "exemplars" / "walking_reel").glob("*.md"))
    assert len(exemplars) == 3


def test_cli_profile_init_from_exemplars(env: Env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from src.cli import app as cli_app

    posts = tmp_path / "posts"
    posts.mkdir()
    for i in range(1, 4):
        (posts / f"p{i}.txt").write_text(f"Exemplar post number {i} about walking.\n")

    monkeypatch.setattr("src.cli._repo_root", lambda: env.root)
    result = CliRunner().invoke(
        cli_app,
        [
            "profile",
            "init",
            "--slug",
            "ex-brand",
            "--display-name",
            "Ex Brand",
            "--persona",
            "A short persona",
            "--audience",
            "Walkers",
            "--from-exemplars",
            str(posts),
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    dest = env.private / "profiles" / "ex-brand"
    assert (dest / "rules" / "exemplars" / "walking_reel" / "01-p1.md").is_file()
