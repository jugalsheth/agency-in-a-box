from __future__ import annotations

import zipfile
from pathlib import Path

from PIL import Image

from src.producer import (
    assemble_producer_artifacts,
    build_caption,
    build_shot_list,
    build_teleprompter,
    hashtag_rotation,
    load_theme,
    render_carousel_pngs,
    render_linkedin_png,
)
from src.publish_check import content_sha256

REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "examples" / "sample-creator"
GOOD = (REPO / "evals" / "fixtures" / "draft_good_walking_reel.txt").read_text(
    encoding="utf-8"
)


def test_render_linkedin_exact_dimensions(tmp_path: Path) -> None:
    out = tmp_path / "li.png"
    theme = load_theme(SAMPLE)
    render_linkedin_png("Quiet walks win", out, theme=theme)
    with Image.open(out) as img:
        assert img.size == (1200, 627)


def test_render_carousel_exact_dimensions(tmp_path: Path) -> None:
    slides_md = (
        "## Slide 1\nQuiet walks win\n\n"
        "## Slide 2\nDrop the watch\n\n"
        "## Slide 3\nCount bridges\n\n"
        "## Slide 4\nBreathe easier\n\n"
        "## Slide 5\nKeep it local\n\n"
        "## Slide 6\nTry it tomorrow\n"
    )
    theme = load_theme(SAMPLE)
    paths = render_carousel_pngs(slides_md, tmp_path, theme=theme)
    assert len(paths) == 6
    for path in paths:
        with Image.open(path) as img:
            assert img.size == (1080, 1350)
        # Gated text should be present in filename sequence; content hashed for stability
        assert path.stat().st_size > 1000


def test_hashtag_rotation_stable_per_hash() -> None:
    pool = ["walking", "recovery", "habits", "fitness", "calm", "zone2", "restday"]
    a1 = hashtag_rotation(pool, content_hash="aaa", n=5)
    a2 = hashtag_rotation(pool, content_hash="aaa", n=5)
    b = hashtag_rotation(pool, content_hash="bbb", n=5)
    assert a1 == a2
    assert a1 != b
    assert len(a1) == 5


def test_shot_list_one_per_beat_plus_broll() -> None:
    text = build_shot_list(GOOD, profile_dir=SAMPLE)
    assert "hook" in text.lower() or "Shot 1" in text
    lines = [ln for ln in text.splitlines() if ln.strip().startswith("-")]
    assert len(lines) >= 5
    assert "oak" in text.lower() or "pavement" in text.lower() or "B-roll" in text


def test_teleprompter_strips_citations() -> None:
    raw, md = build_teleprompter(GOOD)
    assert "[S1]" not in raw
    assert "Sources:" in md or "sources" in md.lower()
    assert "\n" in raw


def test_caption_includes_sources_line_and_hashtags() -> None:
    sources = [
        type(
            "S",
            (),
            {
                "id": "S1",
                "title": "Easy walks",
                "url": "https://example.com/walks",
                "verified_facts": ["easy walks help"],
            },
        )()
    ]
    caption = build_caption(
        GOOD,
        profile_dir=SAMPLE,
        sources=sources,  # type: ignore[arg-type]
        content_hash=content_sha256(GOOD),
    )
    assert "Sources:" in caption
    assert "#" in caption
    assert caption.count("#") <= 8


def test_assemble_producer_artifacts_and_zip_scrub(tmp_path: Path) -> None:
    pack_dir = tmp_path / "pack"
    pack_dir.mkdir()
    (pack_dir / "reel_script.txt").write_text(GOOD, encoding="utf-8")
    slides = (
        "## Slide 1\nQuiet walks win\n\n"
        "## Slide 2\nDrop the watch\n\n"
        "## Slide 3\nCount bridges\n\n"
        "## Slide 4\nBreathe easier\n\n"
        "## Slide 5\nKeep it local\n\n"
        "## Slide 6\nTry it tomorrow\n"
    )
    (pack_dir / "carousel").mkdir()
    (pack_dir / "carousel" / "slides.md").write_text(slides, encoding="utf-8")
    (pack_dir / "linkedin_post.txt").write_text("Quiet walks win\n" * 40, encoding="utf-8")
    (pack_dir / "pack.json").write_text(
        '{"pack_id":"pack_x","run_id":"run_x","profile":"sample",'
        '"claim_set":[],"surfaces":[],"costs":{},"status":"complete",'
        '"primary_format":"walking_reel"}',
        encoding="utf-8",
    )

    class Brief:
        format_type = "walking_reel"
        sources = []

    class State:
        run_id = "run_x"
        final_draft = GOOD
        brief = Brief()
        profile = "sample"

    produced = assemble_producer_artifacts(
        state=State(),  # type: ignore[arg-type]
        pack_dir=pack_dir,
        profile_dir=SAMPLE,
        surfaces_present=["walking_reel", "linkedin_post", "linkedin_carousel"],
    )
    assert (pack_dir / "caption.txt").is_file()
    assert (pack_dir / "shot_list.md").is_file()
    assert (pack_dir / "cover.md").is_file()
    assert (pack_dir / "checklist.md").is_file()
    assert (pack_dir / "reel_script.md").is_file()
    assert (pack_dir / "linkedin_cover.png").is_file()
    assert list((pack_dir / "carousel").glob("slide-*.png"))
    assert "caption.txt" in produced

    # Zip should only include pack files listed / under pack
    export = tmp_path / "export"
    export.mkdir()
    zip_path = export / "pack_x.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        for path in pack_dir.rglob("*"):
            if path.is_file():
                zf.write(path, arcname=str(path.relative_to(pack_dir)))
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
    assert "caption.txt" in names
    assert any(n.startswith("carousel/slide-") for n in names)
    assert not any(".env" in n for n in names)
    assert not any("trace" in n for n in names)
