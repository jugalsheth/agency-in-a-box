from __future__ import annotations

from pathlib import Path

from fastapi import Depends


def get_repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def get_runs_dir(repo_root: Path = Depends(get_repo_root)) -> Path:
    return repo_root / "runs"


def get_config_path(repo_root: Path = Depends(get_repo_root)) -> Path:
    return repo_root / "config.yaml"
