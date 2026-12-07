from __future__ import annotations

import hashlib
import subprocess
from datetime import datetime
from pathlib import Path

from src.persist import atomic_write_text
from src.schemas import ApprovalManifest, SurfaceHashItem

_QUOTES = {
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u00ab": '"',
    "\u00bb": '"',
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
}
_DASHES = {
    "\u2014": "-",
    "\u2013": "-",
    "\u2212": "-",
}


class HashMismatchError(RuntimeError):
    def __init__(self, expected: str, actual: str) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"approval hash mismatch: expected {expected} actual {actual}"
        )


def canonicalize(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    for src, dst in {**_QUOTES, **_DASHES}.items():
        normalized = normalized.replace(src, dst)
    lines = [line.rstrip(" \t") for line in normalized.split("\n")]
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def content_sha256(text: str) -> str:
    payload = canonicalize(text).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def write_approval_manifest(
    run_id: str,
    approved_text: str,
    *,
    runs_dir: Path,
    rule_commit_sha: str,
    approved_at: datetime,
    surface_hashes: list[SurfaceHashItem] | None = None,
) -> ApprovalManifest:
    canonical = canonicalize(approved_text)
    manifest = ApprovalManifest(
        run_id=run_id,
        normalized_sha256=content_sha256(canonical),
        rule_commit_sha=rule_commit_sha,
        approved_at=approved_at,
        approved_text=canonical,
        surface_hashes=list(surface_hashes or []),
    )
    path = runs_dir / run_id / "approval_manifest.json"
    atomic_write_text(path, manifest.model_dump_json())
    return manifest


def load_approval_manifest(run_id: str, *, runs_dir: Path) -> ApprovalManifest:
    path = runs_dir / run_id / "approval_manifest.json"
    return ApprovalManifest.model_validate_json(path.read_text(encoding="utf-8"))


def verify_hash(run_id: str, file_path: Path, *, runs_dir: Path) -> None:
    manifest = load_approval_manifest(run_id, runs_dir=runs_dir)
    actual = content_sha256(Path(file_path).read_text(encoding="utf-8"))
    if actual != manifest.normalized_sha256:
        raise HashMismatchError(manifest.normalized_sha256, actual)
    for item in manifest.surface_hashes:
        path = runs_dir / run_id / item.path
        if not path.is_file():
            raise HashMismatchError(item.sha256, "missing:" + item.path)
        actual_s = content_sha256(path.read_text(encoding="utf-8"))
        if actual_s != item.sha256:
            raise HashMismatchError(item.sha256, actual_s)


def current_rule_commit_sha(repo_root: Path) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()
