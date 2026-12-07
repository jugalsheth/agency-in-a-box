from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.derivatives import check_text_claim_fidelity, extract_claims
from src.pack import assemble_pack, export_pack_zip, load_pack
from src.publish_check import content_sha256, verify_hash, write_approval_manifest
from src.schemas import (
    ContentBrief,
    ContentPack,
    RunState,
    SourceItem,
    SurfaceDraft,
    SurfaceHashItem,
)

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"
GOOD = (REPO / "evals" / "fixtures" / "draft_good_walking_reel.txt").read_text(
    encoding="utf-8"
)


def _brief() -> ContentBrief:
    return ContentBrief(
        topic="easy walks",
        format_type="walking_reel",
        angle="keep it simple",
        target_word_min=80,
        target_word_max=140,
        sources=[],
    )


def _state(run_id: str = "run_pack") -> RunState:
    now = datetime.now(timezone.utc)
    return RunState(
        run_id=run_id,
        profile="sample",
        status="PASSED_GATE",
        created_at=now,
        updated_at=now,
        raw_prompt="easy walks",
        brief=_brief(),
        final_draft=GOOD,
    )


class PackClient:
    """Returns SurfaceDraft / DerivativePack shaped responses by step."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def complete(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        response_format: type | None = None,
        tools: list | None = None,
        step: str = "complete",
    ) -> object:
        self.calls.append(step)
        if response_format is not None and response_format.__name__ == "DerivativePack":
            from src.schemas import DerivativePack

            return type(
                "R",
                (),
                {
                    "parsed": DerivativePack(
                        linkedin_stub=GOOD[:400],
                        hook_1="Easy walks win",
                        hook_2="Leave the watch",
                        hook_3="Count bridges",
                    )
                },
            )()
        # Surface drafts: reuse primary text for fidelity; pad for LinkedIn chars
        text = GOOD
        if "linkedin_post" in step:
            text = GOOD
            while len(text) < 900:
                text += " Keep the tip plain and local.\n"
            text += "\n#walking #recovery #habits #fitness #calm"
        elif "linkedin_carousel" in step:
            text = (
                "## Slide 1\nQuiet walks win\n\n"
                "## Slide 2\nDrop the watch\n\n"
                "## Slide 3\nCount bridges\n\n"
                "## Slide 4\nBreathe easier\n\n"
                "## Slide 5\nKeep it local\n\n"
                "## Slide 6\nTry it tomorrow\n"
            )
        elif "newsletter_item" in step:
            # Avoid novel negations/numbers vs primary fixture; stay in word band.
            text = (
                "This week I kept recovery simple with the same easy walk tip. "
                "No racing. No phone scrolling. Just enough air to reset between "
                "meetings that stacked too tightly. I treated the walk like a "
                "recurring appointment instead of an optional reward at the end of "
                "a perfect day. The weather stayed ordinary. The playlist stayed off. "
                "I counted bridges instead of minutes until my shoulders dropped. "
                "If you try one thing, put the walk on the calendar like a meeting "
                "you would keep with a colleague. Soft dashboards can wait. "
                "Borrow the habit for five weekdays and notice your evenings after "
                "the same calm loop past the oak trees while you breathe a little "
                "deeper. Pick one block. Tomorrow, do the same route again. "
                "That is the whole habit for a noisy week.\n\n"
                "— Jordan\n"
            )
        elif "talking_head" in step:
            text = GOOD
        return type("R", (), {"parsed": SurfaceDraft(text=text)})()


def test_extract_claims_and_reject_novel_number() -> None:
    claims = extract_claims("Walk 20 minutes at an easy pace.")
    assert any(c.text == "20" for c in claims)
    bad = check_text_claim_fidelity(
        "Walk 20 minutes at an easy pace.",
        "Walk 20 minutes; this cuts injury risk by 40%.",
    )
    assert bad.passed is False
    assert any("40%" in c for c in bad.novel_claims)


def test_assemble_pack_shares_claim_set_and_partial_failure(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    state = _state("run_ok")
    client = PackClient()

    pack = assemble_pack(
        state,
        profile_dir=SAMPLE,
        runs_dir=runs,
        client=client,
        formats=["walking_reel", "linkedin_post", "newsletter_item"],
    )
    assert isinstance(pack, ContentPack)
    assert pack.run_id == "run_ok"
    assert pack.claim_set
    formats = {s.format for s in pack.surfaces}
    assert "walking_reel" in formats
    assert "linkedin_post" in formats
    assert pack.status == "complete"
    assert (runs / "run_ok" / "pack" / "pack.json").is_file()
    assert (runs / "run_ok" / "pack" / "reel_script.txt").is_file()
    assert (runs / "run_ok" / "pack" / "hooks.md").is_file()
    assert (runs / "run_ok" / "pack" / "linkedin_post.txt").is_file()

    # Force a novel-number surface to fail while others succeed
    class BadNewsClient(PackClient):
        def complete(self, role: str, messages: list[dict[str, Any]], **kwargs: Any) -> object:
            step = kwargs.get("step", "complete")
            if "newsletter_item" in str(step):
                self.calls.append(step)
                return type(
                    "R",
                    (),
                    {"parsed": SurfaceDraft(text=GOOD + " This boosts VO2 by 37%.")},
                )()
            return super().complete(role, messages, **kwargs)

    state2 = _state("run_partial")
    pack2 = assemble_pack(
        state2,
        profile_dir=SAMPLE,
        runs_dir=runs,
        client=BadNewsClient(),
        formats=["walking_reel", "newsletter_item"],
    )
    assert pack2.status == "partial"
    news = next(s for s in pack2.surfaces if s.format == "newsletter_item")
    assert news.status == "failed"
    primary = next(s for s in pack2.surfaces if s.format == "walking_reel")
    assert primary.status == "ok"


def test_pack_export_zip_contains_only_pack_files(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    state = _state("run_zip")
    assemble_pack(
        state,
        profile_dir=SAMPLE,
        runs_dir=runs,
        client=PackClient(),
        formats=["walking_reel"],
    )
    # decoy outside pack
    (runs / "run_zip" / "trace.jsonl").write_text("{}\n", encoding="utf-8")
    zip_path = export_pack_zip("run_zip", runs_dir=runs)
    assert zip_path.is_file()
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert "pack.json" in names
    assert "reel_script.txt" in names
    assert not any("trace" in n for n in names)
    assert not any(".env" in n for n in names)
    assert (runs / "run_zip" / "export" / "exported.json").is_file()


def test_pack_export_can_exclude_formats(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    runs.mkdir()
    state = _state("run_excl")
    assemble_pack(
        state,
        profile_dir=SAMPLE,
        runs_dir=runs,
        client=PackClient(),
        formats=["walking_reel", "linkedin_post"],
    )
    zip_path = export_pack_zip(
        "run_excl",
        runs_dir=runs,
        exclude_formats=["linkedin_post"],
    )
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert "reel_script.txt" in names
    assert "linkedin_post.txt" not in names


def test_phase1_manifest_still_verifies_without_surface_hashes(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    run_id = "run_legacy"
    (runs / run_id).mkdir(parents=True)
    text = "Approved draft text."
    write_approval_manifest(
        run_id,
        text,
        runs_dir=runs,
        rule_commit_sha="a" * 40,
        approved_at=datetime.now(timezone.utc),
    )
    path = runs / run_id / "approved.txt"
    path.write_text(text + "\n", encoding="utf-8")
    # canonicalize strips trailing issues — write canonical form
    from src.publish_check import canonicalize

    path.write_text(canonicalize(text) + "\n", encoding="utf-8")
    # verify_hash compares canonicalize of file content
    path.write_text(text, encoding="utf-8")
    verify_hash(run_id, path, runs_dir=runs)


def test_pack_approval_surface_hashes_verify(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    state = _state("run_hash")
    pack = assemble_pack(
        state,
        profile_dir=SAMPLE,
        runs_dir=runs,
        client=PackClient(),
        formats=["walking_reel"],
    )
    surface = pack.surfaces[0]
    primary = runs / "run_hash" / "pack" / "reel_script.txt"
    approved = primary.read_text(encoding="utf-8")
    write_approval_manifest(
        "run_hash",
        approved,
        runs_dir=runs,
        rule_commit_sha="b" * 40,
        approved_at=datetime.now(timezone.utc),
        surface_hashes=[
            SurfaceHashItem(
                format=surface.format,
                path=surface.path,
                sha256=surface.sha256,
            )
        ],
    )
    verify_hash("run_hash", primary, runs_dir=runs)


def test_load_pack_roundtrip(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    assemble_pack(
        _state("run_load"),
        profile_dir=SAMPLE,
        runs_dir=runs,
        client=PackClient(),
        formats=["walking_reel"],
    )
    loaded = load_pack("run_load", runs_dir=runs)
    assert loaded is not None
    assert loaded.pack_id == "pack_run_load"
    raw = json.loads((runs / "run_load" / "pack" / "pack.json").read_text())
    assert raw["run_id"] == "run_load"
