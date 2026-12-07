from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFont

from src.formats import split_carousel_slides
from src.publish_check import content_sha256
from src.schemas import RunState, SourceItem

CAROUSEL_SIZE = (1080, 1350)
LINKEDIN_SIZE = (1200, 627)
_CITATION = re.compile(r"\[S\d+\]", re.IGNORECASE)
_HASHTAG_POOL = re.compile(
    r"Pool:\s*(.+)$", re.IGNORECASE | re.MULTILINE
)
_BROLL = re.compile(r"^-\s+(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class Theme:
    bg: str = "#1b3a2f"
    fg: str = "#f4f1ea"
    accent: str = "#c4a35a"
    logo_text: str = "Agency"


def load_theme(profile_dir: Path) -> Theme:
    path = profile_dir / "profile.yaml"
    if not path.is_file():
        return Theme()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        return Theme()
    theme = raw.get("theme") or {}
    if not isinstance(theme, dict):
        return Theme()
    return Theme(
        bg=str(theme.get("bg", Theme.bg)),
        fg=str(theme.get("fg", Theme.fg)),
        accent=str(theme.get("accent", Theme.accent)),
        logo_text=str(theme.get("logo_text", Theme.logo_text)),
    )


def _font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    for name in (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/Library/Fonts/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        path = Path(name)
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex(color: str) -> tuple[int, int, int]:
    value = color.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        trial = f"{current} {word}"
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def render_linkedin_png(text: str, out_path: Path, *, theme: Theme) -> Path:
    img = Image.new("RGB", LINKEDIN_SIZE, _hex(theme.bg))
    draw = ImageDraw.Draw(img)
    title_font = _font(54)
    logo_font = _font(28)
    hook = text.strip().split("\n")[0][:120]
    lines = _wrap(draw, hook, title_font, LINKEDIN_SIZE[0] - 120)
    y = 180
    for line in lines[:5]:
        draw.text((60, y), line, fill=_hex(theme.fg), font=title_font)
        y += 70
    draw.rectangle((60, LINKEDIN_SIZE[1] - 90, 200, LINKEDIN_SIZE[1] - 82), fill=_hex(theme.accent))
    draw.text(
        (60, LINKEDIN_SIZE[1] - 70),
        theme.logo_text[:40],
        fill=_hex(theme.accent),
        font=logo_font,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def render_carousel_pngs(
    slides_md: str,
    out_dir: Path,
    *,
    theme: Theme,
) -> list[Path]:
    slides = split_carousel_slides(slides_md)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    title_font = _font(64)
    body_font = _font(42)
    logo_font = _font(26)
    for i, slide in enumerate(slides, start=1):
        img = Image.new("RGB", CAROUSEL_SIZE, _hex(theme.bg))
        draw = ImageDraw.Draw(img)
        font = title_font if i == 1 else body_font
        lines = _wrap(draw, slide.replace("\n", " ").strip(), font, CAROUSEL_SIZE[0] - 120)
        y = 420 if i == 1 else 360
        for line in lines[:8]:
            draw.text((60, y), line, fill=_hex(theme.fg), font=font)
            y += 72 if i == 1 else 56
        draw.text(
            (60, CAROUSEL_SIZE[1] - 80),
            f"{theme.logo_text} · {i}/{len(slides)}",
            fill=_hex(theme.accent),
            font=logo_font,
        )
        path = out_dir / f"slide-{i:02d}.png"
        img.save(path, format="PNG")
        paths.append(path)
    return paths


def hashtag_rotation(pool: list[str], *, content_hash: str, n: int) -> list[str]:
    if not pool or n <= 0:
        return []
    seed = int(content_hash[:8], 16) if content_hash else 0
    ordered = list(pool)
    # Deterministic rotate + take n unique
    start = seed % len(ordered)
    rotated = ordered[start:] + ordered[:start]
    # Secondary shuffle by hashing each tag with content hash
    scored = sorted(
        rotated,
        key=lambda tag: hashlib.sha256(f"{content_hash}:{tag}".encode()).hexdigest(),
    )
    return scored[: min(n, len(scored))]


def _hashtag_pool(profile_dir: Path) -> list[str]:
    path = profile_dir / "rules" / "strategy.md"
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8")
    match = _HASHTAG_POOL.search(text)
    if not match:
        return []
    raw = match.group(1)
    return [p.strip().lstrip("#") for p in raw.split(",") if p.strip()]


def _broll_lines(profile_dir: Path) -> list[str]:
    path = profile_dir / "rules" / "shot_library.md"
    if not path.is_file():
        return []
    return [m.group(1).strip() for m in _BROLL.finditer(path.read_text(encoding="utf-8"))]


def build_shot_list(script: str, *, profile_dir: Path) -> str:
    # Beat split using format structure markers / sentence groups
    cleaned = _CITATION.sub("", script).strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    beats = {
        "hook": sentences[:1],
        "point": sentences[1:3] or sentences[:1],
        "artifact": sentences[3:4] or sentences[-2:-1] or sentences[-1:],
        "cta": sentences[-1:],
    }
    lines = ["# Shot list", ""]
    idx = 1
    for name, parts in beats.items():
        bit = " ".join(parts)[:80]
        lines.append(f"- Shot {idx} ({name}): film — {bit} (~4s)")
        idx += 1
    lines.append("")
    lines.append("## Standard B-roll")
    for broll in _broll_lines(profile_dir)[:2]:
        lines.append(f"- B-roll: {broll}")
    return "\n".join(lines) + "\n"


def build_cover_options(script: str) -> str:
    first = script.strip().split("\n")[0]
    words = first.replace(".", "").split()
    option = " ".join(words[:5]) if words else "Quiet tip"
    return (
        "# Cover / title text\n\n"
        f"- Primary (≤5 words): {option}\n"
        f"- Alt: Easy walk tip\n"
    )


def build_teleprompter(script: str) -> tuple[str, str]:
    sources = _CITATION.findall(script)
    cleaned = _CITATION.sub("", script)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    raw_lines = []
    if sentences:
        raw_lines.append(f"HOOK: {sentences[0]}")
        raw_lines.extend(sentences[1:])
    raw = "\n".join(raw_lines) + "\n"
    md = "# Teleprompter\n\n"
    if sentences:
        md += f"## Hook\n\n{sentences[0]}\n\n"
        md += "## Beats\n\n"
        for s in sentences[1:]:
            md += f"- {s}\n"
    if sources:
        md += "\n## Sources (not spoken)\n\n"
        for sid in sources:
            md += f"- {sid}\n"
    return raw, md


def build_caption(
    script: str,
    *,
    profile_dir: Path,
    sources: list[SourceItem],
    content_hash: str,
) -> str:
    story = _CITATION.sub("", script).strip()
    # Keep caption shorter: first 2 sentences
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", story) if s.strip()]
    body = " ".join(sentences[:2]) if sentences else story[:280]
    tags = hashtag_rotation(_hashtag_pool(profile_dir), content_hash=content_hash, n=5)
    tag_line = " ".join(f"#{t}" for t in tags)
    lines = [body, "", tag_line]
    if sources:
        lines.append("")
        lines.append("Sources:")
        for src in sources:
            lines.append(f"- [{src.id}] {src.title} — {src.url}")
        lines.append("(You may delete the Sources line before posting.)")
    return "\n".join(lines).strip() + "\n"


def build_checklist(
    *,
    run_id: str,
    surfaces: list[str],
    has_primary_source: bool,
) -> str:
    lines = [
        "# Posting checklist",
        "",
        f"- Verify hash before posting: `agency verify-hash {run_id} <file>`",
        "- Approve ≠ publish: you post manually from this pack.",
        "",
    ]
    if "walking_reel" in surfaces or "talking_head" in surfaces:
        lines += [
            "## Reel",
            "- Record from `reel_script.txt` (teleprompter).",
            "- Use `shot_list.md` for B-roll.",
            "- Post reel; pin a comment with tomorrow's hook from `hooks.md`.",
            "",
        ]
    if "linkedin_post" in surfaces:
        lines += [
            "## LinkedIn post",
            "- Paste `linkedin_post.txt`.",
            "- Attach `linkedin_cover.png` (or use a cover frame from the reel).",
        ]
        if has_primary_source:
            lines.append("- Add the primary source URL as the first comment.")
        lines.append("")
    if "linkedin_carousel" in surfaces:
        lines += [
            "## Carousel",
            "- Upload `carousel/slide-*.png` in order.",
            "- Caption can reuse the reel caption without spoken-stat rules.",
            "",
        ]
    if "newsletter_item" in surfaces:
        lines += [
            "## Newsletter",
            "- Paste `newsletter_item.md` into your newsletter tool.",
            "- Confirm it reads standalone (no reel references).",
            "",
        ]
    return "\n".join(lines)


def assemble_producer_artifacts(
    *,
    state: RunState,
    pack_dir: Path,
    profile_dir: Path,
    surfaces_present: list[str],
) -> list[str]:
    """Write deterministic pack extras. Returns relative paths created."""
    assert state.brief is not None
    draft = state.final_draft or ""
    theme = load_theme(profile_dir)
    created: list[str] = []
    content_hash = content_sha256(draft)

    raw, md = build_teleprompter(draft)
    (pack_dir / "reel_script.txt").write_text(raw, encoding="utf-8")
    (pack_dir / "reel_script.md").write_text(md, encoding="utf-8")
    created.extend(["reel_script.txt", "reel_script.md"])

    shot = build_shot_list(draft, profile_dir=profile_dir)
    (pack_dir / "shot_list.md").write_text(shot, encoding="utf-8")
    created.append("shot_list.md")

    cover = build_cover_options(draft)
    (pack_dir / "cover.md").write_text(cover, encoding="utf-8")
    created.append("cover.md")

    caption = build_caption(
        draft,
        profile_dir=profile_dir,
        sources=list(state.brief.sources),
        content_hash=content_hash,
    )
    (pack_dir / "caption.txt").write_text(caption, encoding="utf-8")
    created.append("caption.txt")

    checklist = build_checklist(
        run_id=state.run_id,
        surfaces=surfaces_present,
        has_primary_source=bool(state.brief.sources),
    )
    (pack_dir / "checklist.md").write_text(checklist, encoding="utf-8")
    created.append("checklist.md")

    if "linkedin_post" in surfaces_present:
        li_text = draft
        li_path = pack_dir / "linkedin_post.txt"
        if li_path.is_file():
            li_text = li_path.read_text(encoding="utf-8")
        render_linkedin_png(li_text, pack_dir / "linkedin_cover.png", theme=theme)
        created.append("linkedin_cover.png")

    slides_path = pack_dir / "carousel" / "slides.md"
    if "linkedin_carousel" in surfaces_present and slides_path.is_file():
        pngs = render_carousel_pngs(
            slides_path.read_text(encoding="utf-8"),
            pack_dir / "carousel",
            theme=theme,
        )
        created.extend(f"carousel/{p.name}" for p in pngs)

    return created
