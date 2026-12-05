from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_sample_creator_profile_files_exist() -> None:
    profile = REPO_ROOT / "examples" / "sample-creator"
    assert (profile / "rules" / "brand.md").is_file()
    assert (profile / "rules" / "gatekeeper.md").is_file()
    assert (profile / "rules" / "formats" / "walking_reel.md").is_file()
    assert (profile / "state" / "moments.json").is_file()
    assert (profile / "state" / "topics.json").is_file()
    assert (profile / "state" / "hooks.json").is_file()


def test_config_and_env_example_exist() -> None:
    assert (REPO_ROOT / "config.yaml").is_file()
    assert (REPO_ROOT / ".env.example").is_file()
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore
