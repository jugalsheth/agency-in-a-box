from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


ReasoningEffort = Literal["minimal", "low", "medium", "high"]
ProfileName = str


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


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _provider_family(model: str) -> str:
    return model.split("/", 1)[0]


def _resolve_profile_dir(
    *,
    profile: ProfileName,
    repo_root: Path,
    environ: Mapping[str, str],
) -> Path:
    if profile == "sample":
        return (repo_root / "examples" / "sample-creator").resolve()

    raw = environ.get("AGENCY_PRIVATE_DIR", "").strip()
    if not raw:
        raise ValueError(
            "AGENCY_PRIVATE_DIR is required when profile is not 'sample'"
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


_PATCHABLE_ROLE_KEYS = ("model", "reasoning_effort")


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


def save_role_overrides(
    config_path: Path,
    updates: Mapping[str, Mapping[str, str]],
    *,
    allow_same_family: bool = False,
) -> None:
    """Patch role `model` / `reasoning_effort` in config YAML; write only if valid."""
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"config at {config_path} must be a mapping")
    roles_raw = raw.get("roles")
    if not isinstance(roles_raw, dict):
        raise ValueError("config.yaml roles must be a mapping")

    _apply_role_updates(roles_raw, updates)
    roles = {name: RoleConfig.model_validate(cfg) for name, cfg in roles_raw.items()}
    _assert_cross_family(roles, allow_same_family=allow_same_family)

    config_path.write_text(
        yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def load_config(
    *,
    profile: ProfileName = "sample",
    config_path: Path | None = None,
    allow_same_family: bool = False,
    repo_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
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
    return AppConfig(
        budgets=budgets,
        roles=roles,
        profile=profile,
        profile_dir=profile_dir,
        config_path=path,
        pricing_overrides=pricing_overrides,
    )
