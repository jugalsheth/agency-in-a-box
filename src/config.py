from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from src.formats import (
    assert_enabled_format_files,
    formats_enabled_is_explicit,
    load_formats_enabled,
)
from src.persist import atomic_write_text
from src.runtime_paths import resource_root


ReasoningEffort = Literal["minimal", "low", "medium", "high"]
ProfileName = str

ROLE_OVERLAY_FILENAME = "roles.overlay.yaml"
_PATCHABLE_ROLE_KEYS = ("model", "reasoning_effort")


class RoleConfig(BaseModel):
    model: str
    fallback_model: str
    reasoning_effort: ReasoningEffort
    temperature: float
    max_tokens: int


class Budgets(BaseModel):
    max_rounds: int
    max_usd_per_run: float
    max_call_seconds: int
    max_run_seconds: int
    max_input_tokens_per_run: int
    max_output_tokens_per_run: int


class ResearchConfig(BaseModel):
    search_enabled: bool = False


class ModelPricing(BaseModel):
    input_per_1m: float
    output_per_1m: float


class AppConfig(BaseModel):
    budgets: Budgets
    roles: dict[str, RoleConfig]
    profile: ProfileName
    profile_dir: Path
    config_path: Path
    pricing_overrides: dict[str, ModelPricing] = Field(default_factory=dict)
    research: ResearchConfig = Field(default_factory=ResearchConfig)


def _default_repo_root() -> Path:
    return resource_root()


def _provider_family(model: str) -> str:
    return model.split("/", 1)[0]


_PUBLIC_PROFILES: dict[str, str] = {
    "sample": "sample-creator",
    "sample-tech-educator": "sample-tech-educator",
}


def list_public_profile_slugs() -> list[str]:
    """Public in-repo sample profile slugs, with sample first."""
    names = sorted(_PUBLIC_PROFILES.keys())
    if "sample" in names:
        return ["sample"] + [n for n in names if n != "sample"]
    return names


def _resolve_profile_dir(
    *,
    profile: ProfileName,
    repo_root: Path,
    environ: Mapping[str, str],
) -> Path:
    example_name = _PUBLIC_PROFILES.get(profile)
    if example_name is not None:
        return (repo_root / "examples" / example_name).resolve()

    raw = environ.get("AGENCY_PRIVATE_DIR", "").strip()
    if not raw:
        raise ValueError(
            "AGENCY_PRIVATE_DIR is required when profile is not a public sample "
            f"(known: {', '.join(sorted(_PUBLIC_PROFILES))})"
        )

    private_dir = Path(raw).expanduser().resolve()
    repo_resolved = repo_root.resolve()
    try:
        private_dir.relative_to(repo_resolved)
    except ValueError:
        named = private_dir / "profiles" / profile
        if named.is_dir():
            return named.resolve()
        if profile == "private":
            return private_dir
        raise ValueError(
            f"profile '{profile}' not found under {private_dir / 'profiles'}"
        ) from None

    raise ValueError(
        "AGENCY_PRIVATE_DIR must not point inside the public repository"
    )


def _assert_cross_family(roles: dict[str, RoleConfig], *, allow_same_family: bool) -> None:
    if allow_same_family:
        return
    if "drafter" not in roles or "gate_judge" not in roles:
        raise ValueError("config.yaml must define roles.drafter and roles.gate_judge")

    drafter_family = _provider_family(roles["drafter"].model)
    judge_family = _provider_family(roles["gate_judge"].model)
    if drafter_family == judge_family:
        raise ValueError(
            "gate_judge model family must differ from drafter "
            f"(both are '{drafter_family}'); pass allow_same_family=True to override"
        )


def _default_catalog_priced(model: str) -> bool:
    # Lazy import: src.llm imports src.config, and litellm lives only in src.llm.
    from src.llm import model_has_litellm_price

    return model_has_litellm_price(model)


def _unpriced_models(
    roles: Mapping[str, RoleConfig],
    pricing_overrides: Mapping[str, ModelPricing],
    is_catalog_priced: Callable[[str], bool],
) -> list[tuple[str, str, str]]:
    missing: list[tuple[str, str, str]] = []
    for role_name, role in roles.items():
        for field in ("model", "fallback_model"):
            model = getattr(role, field)
            if model in pricing_overrides or is_catalog_priced(model):
                continue
            missing.append((role_name, field, model))
    return missing


def assert_models_priced(
    roles: Mapping[str, RoleConfig],
    pricing_overrides: Mapping[str, ModelPricing],
    *,
    is_catalog_priced: Callable[[str], bool] | None = None,
) -> None:
    """Fail fast if any role model/fallback has no LiteLLM price or override."""
    checker = is_catalog_priced or _default_catalog_priced
    missing = _unpriced_models(roles, pricing_overrides, checker)
    if not missing:
        return
    detail = "; ".join(f"{r}.{f}='{m}'" for r, f, m in missing)
    raise ValueError(
        f"unpriced model(s): {detail}. Each role model and fallback_model needs "
        "a LiteLLM catalog price or an exact key in pricing_overrides (config.yaml)"
    )


def _apply_role_updates(
    roles_raw: dict[str, object],
    updates: Mapping[str, Mapping[str, str]],
) -> None:
    for role_name, patch in updates.items():
        role_cfg = roles_raw.get(role_name)
        if not isinstance(role_cfg, dict):
            raise ValueError(f"unknown role '{role_name}' in config")
        for key in _PATCHABLE_ROLE_KEYS:
            if key in patch:
                role_cfg[key] = patch[key]


def _roles_to_raw(roles: dict[str, RoleConfig]) -> dict[str, object]:
    return {name: role.model_dump() for name, role in roles.items()}


def _read_overlay_updates(profile_dir: Path) -> dict[str, dict[str, str]]:
    path = profile_dir / ROLE_OVERLAY_FILENAME
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"overlay at {path} must be a mapping")
    roles_raw = raw.get("roles", {})
    if roles_raw is None:
        return {}
    if not isinstance(roles_raw, dict):
        raise ValueError(f"overlay roles at {path} must be a mapping")
    updates: dict[str, dict[str, str]] = {}
    for role_name, patch in roles_raw.items():
        if not isinstance(patch, dict):
            raise ValueError(f"overlay role '{role_name}' must be a mapping")
        cleaned = {
            key: str(patch[key])
            for key in _PATCHABLE_ROLE_KEYS
            if key in patch and patch[key] is not None
        }
        if cleaned:
            updates[str(role_name)] = cleaned
    return updates


def _merge_roles_with_overlay(
    roles: dict[str, RoleConfig],
    updates: Mapping[str, Mapping[str, str]],
    *,
    allow_same_family: bool,
) -> dict[str, RoleConfig]:
    if not updates:
        return roles
    roles_raw = _roles_to_raw(roles)
    _apply_role_updates(roles_raw, updates)
    merged = {
        name: RoleConfig.model_validate(cfg) for name, cfg in roles_raw.items()
    }
    _assert_cross_family(merged, allow_same_family=allow_same_family)
    return merged


def _load_base_roles_raw(config_path: Path) -> dict[str, object]:
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"config at {config_path} must be a mapping")
    roles_raw = raw.get("roles", {})
    if not isinstance(roles_raw, dict):
        raise ValueError("config.yaml roles must be a mapping")
    return roles_raw


def save_role_overrides(
    updates: Mapping[str, Mapping[str, str]],
    *,
    profile_dir: Path,
    base_config_path: Path,
    allow_same_family: bool = False,
) -> Path:
    """Write per-profile roles.overlay.yaml; never mutates shared config.yaml."""
    base_roles = {
        name: RoleConfig.model_validate(cfg)
        for name, cfg in _load_base_roles_raw(base_config_path).items()
    }

    existing = _read_overlay_updates(profile_dir)
    combined: dict[str, dict[str, str]] = {k: dict(v) for k, v in existing.items()}
    for role_name, patch in updates.items():
        if role_name not in base_roles:
            raise ValueError(f"unknown role '{role_name}' in config")
        bucket = combined.setdefault(role_name, {})
        for key in _PATCHABLE_ROLE_KEYS:
            if key in patch:
                bucket[key] = patch[key]

    _merge_roles_with_overlay(
        base_roles, combined, allow_same_family=allow_same_family
    )

    lean: dict[str, dict[str, str]] = {}
    for role_name, patch in combined.items():
        base_role = base_roles[role_name]
        diff: dict[str, str] = {}
        for key in _PATCHABLE_ROLE_KEYS:
            if key not in patch:
                continue
            if str(getattr(base_role, key)) != str(patch[key]):
                diff[key] = patch[key]
        if diff:
            lean[role_name] = diff

    overlay_path = profile_dir / ROLE_OVERLAY_FILENAME
    if not lean:
        if overlay_path.exists():
            overlay_path.unlink()
        return overlay_path

    payload = yaml.safe_dump({"roles": lean}, sort_keys=False, allow_unicode=True)
    atomic_write_text(overlay_path, payload)
    return overlay_path


def load_config(
    *,
    profile: ProfileName = "sample",
    config_path: Path | None = None,
    allow_same_family: bool = False,
    repo_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    is_catalog_priced: Callable[[str], bool] | None = None,
) -> AppConfig:
    root = (repo_root or _default_repo_root()).resolve()
    path = (config_path or (root / "config.yaml")).resolve()
    env = environ if environ is not None else os.environ

    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"config at {path} must be a mapping")

    budgets = Budgets.model_validate(raw.get("budgets", {}))
    roles_raw = raw.get("roles", {})
    if not isinstance(roles_raw, dict):
        raise ValueError("config.yaml roles must be a mapping")

    roles = {
        name: RoleConfig.model_validate(role_cfg)
        for name, role_cfg in roles_raw.items()
    }
    _assert_cross_family(roles, allow_same_family=allow_same_family)

    pricing_raw = raw.get("pricing_overrides", {}) or {}
    if not isinstance(pricing_raw, dict):
        raise ValueError("config.yaml pricing_overrides must be a mapping")
    pricing_overrides = {
        name: ModelPricing.model_validate(rates)
        for name, rates in pricing_raw.items()
    }

    profile_dir = _resolve_profile_dir(profile=profile, repo_root=root, environ=env)
    overlay_updates = _read_overlay_updates(profile_dir)
    roles = _merge_roles_with_overlay(
        roles, overlay_updates, allow_same_family=allow_same_family
    )
    assert_models_priced(
        roles, pricing_overrides, is_catalog_priced=is_catalog_priced
    )

    research_raw = raw.get("research", {}) or {}
    if not isinstance(research_raw, dict):
        raise ValueError("config.yaml research must be a mapping")
    research = ResearchConfig.model_validate(research_raw)

    # Enforce format files for public samples and any profile that opts in
    # via formats_enabled. Incomplete private stubs (path-resolution tests)
    # without an explicit list stay loadable.
    enabled_formats = load_formats_enabled(profile_dir)
    if profile in _PUBLIC_PROFILES or formats_enabled_is_explicit(profile_dir):
        assert_enabled_format_files(profile_dir, enabled_formats)

    return AppConfig(
        budgets=budgets,
        roles=roles,
        profile=profile,
        profile_dir=profile_dir,
        config_path=path,
        research=research,
        pricing_overrides=pricing_overrides,
    )
