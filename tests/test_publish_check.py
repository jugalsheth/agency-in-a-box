from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.publish_check import (
    HashMismatchError,
    canonicalize,
    content_sha256,
    load_approval_manifest,
    verify_hash,
    write_approval_manifest,
)
from src.schemas import ApprovalManifest


def test_canonicalize_normalizes_newlines_trailing_ws_quotes_and_dashes() -> None:
    raw = "\u201cQuote\u201d \t\r\nline two\u2014end \r\n"
    assert canonicalize(raw) == '"Quote"\nline two-end'

    raw_singles = "He said \u2018it\u2019s fine\u2019 \u2013 ok \u2212 done.\r\n"
    assert canonicalize(raw_singles) == "He said 'it's fine' - ok - done."

    guillemets = "\u201ehi\u201c and \u00abthere\u00bb"
    assert canonicalize(guillemets) == '"hi" and "there"'


def test_hash_ignores_cosmetic_differences() -> None:
    variants = [
        '"Quote"\nline two-end',
        "\u201cQuote\u201d \t\r\nline two\u2014end \r\n",
        '"Quote"\nline two-end\n',
    ]
    assert len({content_sha256(item) for item in variants}) == 1


def test_hash_changes_on_one_word_edit() -> None:
    assert content_sha256("alpha beta") != content_sha256("alpha gamma")


def test_write_and_read_approval_manifest_roundtrip(tmp_path: Path) -> None:
    when = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    sha = "a" * 40
    text = "Hello world"
    written = write_approval_manifest(
        "run1",
        text,
        runs_dir=tmp_path,
        rule_commit_sha=sha,
        approved_at=when,
    )
    loaded = load_approval_manifest("run1", runs_dir=tmp_path)
    assert isinstance(written, ApprovalManifest)
    assert loaded.run_id == "run1"
    assert loaded.normalized_sha256 == content_sha256(text)
    assert loaded.rule_commit_sha == sha
    assert loaded.approved_at == when
    assert loaded.approved_text
    raw = (tmp_path / "run1" / "approval_manifest.json").read_text(encoding="utf-8")
    for key in (
        "normalized_sha256",
        "rule_commit_sha",
        "approved_at",
        "approved_text",
    ):
        assert key in raw


def test_verify_hash_accepts_canonical_match(tmp_path: Path) -> None:
    when = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    straight = '"Quote"\nline two-end'
    write_approval_manifest(
        "run1",
        straight,
        runs_dir=tmp_path,
        rule_commit_sha="b" * 40,
        approved_at=when,
    )
    curly = tmp_path / "curly.txt"
    curly.write_text("\u201cQuote\u201d \t\r\nline two\u2014end \r\n", encoding="utf-8")
    verify_hash("run1", curly, runs_dir=tmp_path)


def test_verify_hash_fails_loudly_on_one_word_edit(tmp_path: Path) -> None:
    when = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)
    write_approval_manifest(
        "run1",
        "alpha beta",
        runs_dir=tmp_path,
        rule_commit_sha="c" * 40,
        approved_at=when,
    )
    edited = tmp_path / "edited.txt"
    edited.write_text("alpha gamma", encoding="utf-8")
    with pytest.raises(HashMismatchError) as exc_info:
        verify_hash("run1", edited, runs_dir=tmp_path)
    message = str(exc_info.value)
    assert "mismatch" in message
    assert content_sha256("alpha beta") in message
    assert content_sha256("alpha gamma") in message
