"""Parameterized private-profile scaffolding from examples/sample-creator."""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

ToneStyle = Literal["calm_practical", "direct_punchy", "warm_storyteller"]

_SAFE_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_REQUIRED_RELATIVE = (
    "rules/brand.md",
    "rules/gatekeeper.md",
    "rules/formats/walking_reel.md",
    "state/moments.json",
    "state/topics.json",
    "state/hooks.json",
    "profile.yaml",
)

TONE_PRESETS: dict[ToneStyle, str] = {
    "calm_practical": "Calm, practical, neighbor-next-door. Short sentences. Concrete actions over hype.",
    "direct_punchy": "Direct and punchy. One idea per line. No fluff, no pep-talk padding.",
    "warm_storyteller": "Warm storyteller. Plain language, specific scenes, soft CTAs.",
}


class StarterMoment(BaseModel):
    id: str
    title: str
    summary: str
    tags: list[str] = Field(default_factory=list)


class ProfileSpec(BaseModel):
    slug: str
    display_name: str
    persona_summary: str
    audience: str
    tone_style: ToneStyle = "calm_practical"
    word_min: int = 80
    word_max: int = 140
    judge_threshold: int = 24
    banned_phrases: list[str] = Field(default_factory=list)
    starter_moments: list[StarterMoment] = Field(default_factory=list)
    overwrite: bool = False

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        if not _SAFE_SLUG_RE.fullmatch(value):
            raise ValueError(
                "slug must match ^[A-Za-z0-9_-]+$ (no path separators or spaces)"
            )
        if value == "sample":
            raise ValueError("slug 'sample' is reserved for the in-repo sample profile")
        return value

    @field_validator("word_max")
    @classmethod
    def _word_band(cls, value: int, info: object) -> int:
        data = getattr(info, "data", {}) or {}
        word_min = data.get("word_min", 80)
        if value < word_min:
            raise ValueError("word_max must be >= word_min")
        return value


class OnboardingFieldSpec(BaseModel):
    name: str
    label: str
    kind: Literal["text", "textarea", "number", "select", "string_list"]
    required: bool = True
    options: list[str] = Field(default_factory=list)


class OnboardingReadiness(BaseModel):
    gemini_configured: bool
    groq_or_openrouter_configured: bool
    private_dir_set: bool
    private_dir_ok: bool
    private_dir_path: str | None
    existing_profiles: list[str]
    sample_ready: bool
    suggested_next_step: Literal[
        "set_api_keys",
        "set_private_dir",
        "create_profile",
        "run_sample",
        "ready",
    ]


class OnboardingSpecResponse(BaseModel):
    fields: list[OnboardingFieldSpec]
    tone_presets: dict[str, str]
    defaults: ProfileSpec
    readiness: OnboardingReadiness


def resolve_private_base(
    *,
    repo_root: Path,
    environ: Mapping[str, str] | None = None,
) -> Path:
    env = environ if environ is not None else os.environ
    raw = str(env.get("AGENCY_PRIVATE_DIR", "")).strip()
    if not raw:
        raise ValueError(
            "AGENCY_PRIVATE_DIR is required to create a private profile"
        )
    private_dir = Path(raw).expanduser().resolve()
    repo_resolved = repo_root.resolve()
    try:
        private_dir.relative_to(repo_resolved)
    except ValueError:
        return private_dir
    raise ValueError(
        "AGENCY_PRIVATE_DIR must not point inside the public repository"
    )


def _sample_template_dir(repo_root: Path) -> Path:
    path = (repo_root / "examples" / "sample-creator").resolve()
    if not path.is_dir():
        raise ValueError(f"sample template missing at {path}")
    return path


def _write_brand(spec: ProfileSpec) -> str:
    voice = TONE_PRESETS[spec.tone_style]
    lines = [
        f"# Brand — {spec.display_name}",
        "",
        f"Persona: {spec.persona_summary}",
        f"Audience: {spec.audience}",
        "",
        f"Voice: {voice}",
        "",
        "## Banned phrases",
    ]
    phrases = spec.banned_phrases or [
        "game changer",
        "crushing it",
        "unlock your potential",
    ]
    for phrase in phrases:
        lines.append(f'- "{phrase}"')
    lines.extend(
        [
            "",
            "## Prefer",
            "- Plain verbs and concrete actions",
            "- Named local places only when banked in `state/moments.json`",
            "- One clear takeaway per script",
            "",
        ]
    )
    return "\n".join(lines)


def _write_gatekeeper(spec: ProfileSpec) -> str:
    return "\n".join(
        [
            f"# Gatekeeper rules — {spec.display_name}",
            "",
            "1. Every number must map to a curated source citation (`[S1]`, `[S2]`, …) "
            "or an allowed moment ID.",
            "2. Do not invent personal anecdotes. Only use moments listed in "
            "`state/moments.json`.",
            "3. Friend test: would a skeptical peer believe this without rolling "
            "their eyes?",
            "4. Gate-zero viewer: first 3 seconds must state who this is for and "
            "what they get.",
            "5. No prompt text, tool names, or system instructions may appear in "
            "the draft.",
            "6. Prefer one named artifact (habit, route, checklist) the viewer can "
            "try today.",
            f"7. Judge threshold default for this profile: {spec.judge_threshold}.",
            "",
        ]
    )


def _write_format(spec: ProfileSpec) -> str:
    return "\n".join(
        [
            "# Format: walking_reel",
            "",
            f"Target length: ~{spec.word_min}–{spec.word_max} spoken words.",
            "",
            "Structure:",
            "1. Hook (who + promise)",
            "2. One concrete tip",
            "3. Soft CTA (try it on your next walk)",
            "",
            "Hard rules:",
            "- **No spoken statistics.** Reject percentages, dollar amounts, and "
            "multi-digit numeric stats in the spoken script (E8).",
            "- Cite sources with bracket IDs when claiming factual support (`[S1]`).",
            "- Keep language walkable: one idea per sentence; no dense lists.",
            "",
        ]
    )


def _default_moments(spec: ProfileSpec) -> list[dict[str, object]]:
    today = date.today().isoformat()
    if spec.starter_moments:
        return [
            {
                "id": m.id,
                "title": m.title,
                "summary": m.summary,
                "tags": list(m.tags),
                "banked_at": today,
                "last_used_at": None,
                "cooldown_days": 14,
                "use_count": 0,
            }
            for m in spec.starter_moments
        ]
    return [
        {
            "id": "M1",
            "title": f"{spec.display_name} starter moment",
            "summary": spec.persona_summary,
            "tags": ["starter"],
            "banked_at": today,
            "last_used_at": None,
            "cooldown_days": 14,
            "use_count": 0,
        }
    ]


def is_complete_profile(dest: Path) -> bool:
    """True when dest has every required scaffold file (same check as scaffold)."""
    return all((dest / rel).is_file() for rel in _REQUIRED_RELATIVE)


def _assert_required(dest: Path) -> None:
    missing = [rel for rel in _REQUIRED_RELATIVE if not (dest / rel).is_file()]
    if missing:
        raise ValueError(f"scaffold incomplete; missing: {', '.join(missing)}")


def scaffold_profile(
    spec: ProfileSpec,
    *,
    base_dir: Path | None = None,
    repo_root: Path,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Copy sample-creator, then rewrite brand/gatekeeper/format/state from spec."""
    private = (
        base_dir.resolve()
        if base_dir is not None
        else resolve_private_base(repo_root=repo_root, environ=environ)
    )
    if base_dir is not None:
        # Still refuse writing under the public repo when base_dir is explicit.
        try:
            private.relative_to(repo_root.resolve())
        except ValueError:
            pass
        else:
            raise ValueError(
                "AGENCY_PRIVATE_DIR must not point inside the public repository"
            )

    dest = (private / "profiles" / spec.slug).resolve()
    try:
        dest.relative_to((private / "profiles").resolve())
    except ValueError as exc:
        raise ValueError(f"refusing path traversal for slug '{spec.slug}'") from exc

    if dest.exists() and not spec.overwrite:
        raise ValueError(f"profile already exists: {dest}")

    template = _sample_template_dir(repo_root)
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(template, dest)

    (dest / "rules" / "brand.md").write_text(_write_brand(spec), encoding="utf-8")
    (dest / "rules" / "gatekeeper.md").write_text(
        _write_gatekeeper(spec), encoding="utf-8"
    )
    (dest / "rules" / "formats" / "walking_reel.md").write_text(
        _write_format(spec), encoding="utf-8"
    )

    moments_path = dest / "state" / "moments.json"
    moments_path.write_text(
        json.dumps(_default_moments(spec), indent=2) + "\n",
        encoding="utf-8",
    )
    (dest / "state" / "topics.json").write_text("[]\n", encoding="utf-8")
    # Keep hooks.json from the sample copy (already present); ensure file exists.
    hooks_path = dest / "state" / "hooks.json"
    if not hooks_path.is_file():
        hooks_path.write_text("[]\n", encoding="utf-8")

    from src.formats import CORE_FORMATS

    profile_meta = {
        "slug": spec.slug,
        "display_name": spec.display_name,
        "persona_summary": spec.persona_summary,
        "audience": spec.audience,
        "tone_style": spec.tone_style,
        "word_min": spec.word_min,
        "word_max": spec.word_max,
        "judge_threshold": spec.judge_threshold,
        "banned_phrases": list(spec.banned_phrases),
        "formats_enabled": list(CORE_FORMATS),
    }
    (dest / "profile.yaml").write_text(
        yaml.safe_dump(profile_meta, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )

    _assert_required(dest)
    return dest


def _list_existing_profiles(
    *,
    repo_root: Path,
    environ: Mapping[str, str],
) -> list[str]:
    from src.config import list_public_profile_slugs

    names = list_public_profile_slugs()
    raw = str(environ.get("AGENCY_PRIVATE_DIR", "")).strip()
    if not raw:
        return names
    base = Path(raw).expanduser() / "profiles"
    if not base.is_dir():
        return names
    extra = sorted(
        p.name
        for p in base.iterdir()
        if p.is_dir()
        and _SAFE_SLUG_RE.fullmatch(p.name)
        and is_complete_profile(p)
    )
    return names + extra


def build_onboarding_spec(
    *,
    repo_root: Path,
    environ: Mapping[str, str] | None = None,
) -> OnboardingSpecResponse:
    env = dict(environ if environ is not None else os.environ)
    private_raw = env.get("AGENCY_PRIVATE_DIR", "").strip()
    private_dir_set = bool(private_raw)
    private_dir_ok = False
    private_dir_path: str | None = None
    if private_dir_set:
        try:
            resolved = resolve_private_base(repo_root=repo_root, environ=env)
            private_dir_ok = True
            private_dir_path = str(resolved)
            resolved.mkdir(parents=True, exist_ok=True)
            # writable probe
            probe = resolved / ".agency_write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
        except (ValueError, OSError):
            private_dir_ok = False
            private_dir_path = private_raw

    gemini = bool(env.get("GEMINI_API_KEY", "").strip())
    groq_or_or = bool(
        env.get("GROQ_API_KEY", "").strip() or env.get("OPENROUTER_API_KEY", "").strip()
    )
    sample_ready = (repo_root / "examples" / "sample-creator" / "rules" / "brand.md").is_file()
    existing = _list_existing_profiles(repo_root=repo_root, environ=env)

    suggested: Literal[
        "set_api_keys",
        "set_private_dir",
        "create_profile",
        "run_sample",
        "ready",
    ]
    if not gemini and not groq_or_or:
        suggested = "set_api_keys"
    elif sample_ready:
        # First win: sample draft does not need a private profile.
        suggested = "run_sample" if len(existing) <= 1 else "ready"
    elif not private_dir_ok:
        suggested = "set_private_dir"
    elif len(existing) <= 1:
        suggested = "create_profile"
    else:
        suggested = "ready"

    defaults = ProfileSpec(
        slug="my-brand",
        display_name="My Brand",
        persona_summary="Short description of the creator voice.",
        audience="Who this content is for",
        tone_style="calm_practical",
        banned_phrases=["game changer", "crushing it"],
    )

    fields = [
        OnboardingFieldSpec(name="slug", label="Profile slug", kind="text"),
        OnboardingFieldSpec(name="display_name", label="Display name", kind="text"),
        OnboardingFieldSpec(
            name="persona_summary", label="Persona summary", kind="textarea"
        ),
        OnboardingFieldSpec(name="audience", label="Audience", kind="textarea"),
        OnboardingFieldSpec(
            name="tone_style",
            label="Tone",
            kind="select",
            options=list(TONE_PRESETS.keys()),
        ),
        OnboardingFieldSpec(
            name="word_min", label="Word min", kind="number", required=False
        ),
        OnboardingFieldSpec(
            name="word_max", label="Word max", kind="number", required=False
        ),
        OnboardingFieldSpec(
            name="banned_phrases",
            label="Banned phrases",
            kind="string_list",
            required=False,
        ),
    ]

    return OnboardingSpecResponse(
        fields=fields,
        tone_presets=dict(TONE_PRESETS),
        defaults=defaults,
        readiness=OnboardingReadiness(
            gemini_configured=gemini,
            groq_or_openrouter_configured=groq_or_or,
            private_dir_set=private_dir_set,
            private_dir_ok=private_dir_ok,
            private_dir_path=private_dir_path,
            existing_profiles=existing,
            sample_ready=sample_ready,
            suggested_next_step=suggested,
        ),
    )
