"""Atomic persistence helpers for run artifacts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest


def test_atomic_write_text_creates_parent_and_leaves_no_tmp(tmp_path: Path) -> None:
    from src.persist import atomic_write_text

    path = tmp_path / "nested" / "state.json"
    atomic_write_text(path, '{"ok": true}\n')
    assert path.read_text(encoding="utf-8") == '{"ok": true}\n'
    assert list(path.parent.glob("*.tmp")) == []


def test_atomic_write_text_replaces_existing_and_clears_stale_tmp(
    tmp_path: Path,
) -> None:
    from src.persist import atomic_write_text

    path = tmp_path / "state.json"
    path.write_text("old\n", encoding="utf-8")
    (tmp_path / "state.json.tmp").write_text("garbage\n", encoding="utf-8")
    atomic_write_text(path, "new\n")
    assert path.read_text(encoding="utf-8") == "new\n"
    assert not (tmp_path / "state.json.tmp").exists()


def test_atomic_write_json_roundtrip(tmp_path: Path) -> None:
    from src.persist import atomic_write_json

    path = tmp_path / "payload.json"
    atomic_write_json(path, {"a": 1, "b": ["x"]})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1, "b": ["x"]}
    assert list(tmp_path.glob("*.tmp")) == []


def test_atomic_write_text_keeps_old_if_replace_never_happens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate crash after writing tmp but before os.replace."""
    from src import persist

    path = tmp_path / "state.json"
    path.write_text("stable\n", encoding="utf-8")

    def boom(_src: Path | str, _dst: Path | str) -> None:
        raise OSError("simulated crash before replace")

    monkeypatch.setattr(persist.os, "replace", boom)
    with pytest.raises(OSError, match="simulated crash"):
        persist.atomic_write_text(path, "corrupt\n")
    assert path.read_text(encoding="utf-8") == "stable\n"
