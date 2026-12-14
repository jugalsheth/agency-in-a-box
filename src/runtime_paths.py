"""Resolve checkout files or the read-only resources bundled in a wheel."""

from __future__ import annotations

from pathlib import Path


def is_checkout(root: Path) -> bool:
    return (
        (root / "pyproject.toml").is_file()
        and (root / "config.yaml").is_file()
        and (root / "examples" / "demo" / "replay.json").is_file()
    )


def resource_root(package_dir: Path | None = None) -> Path:
    """Return a root containing config.yaml and examples/.

    In a clone that is the repository. In a wheel, Hatch force-includes the
    same source files under ``src/_resources``; they are not duplicated in
    the repository.
    """
    package = (package_dir or Path(__file__).resolve().parent).resolve()
    checkout = package.parent
    if is_checkout(checkout):
        return checkout
    return package / "_resources"


def demo_runs_dir(root: Path, cwd: Path | None = None) -> Path:
    """Keep clone demos in repo runs/; installed demos write under the cwd."""
    if is_checkout(root):
        return root / "runs"
    return (cwd or Path.cwd()).resolve() / "runs"
