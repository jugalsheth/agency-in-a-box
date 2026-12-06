from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from src.config import load_config, save_role_overrides


REPO_ROOT = Path(__file__).resolve().parents[1]


def _ANY_PRICED(model: str) -> bool:  # noqa: N802 - permissive stub for synthetic models
    return True


def test_load_sample_profile_resolves_examples_dir() -> None:
    cfg = load_config(profile="sample", repo_root=REPO_ROOT)
    assert cfg.profile == "sample"
    assert cfg.profile_dir == (REPO_ROOT / "examples" / "sample-creator").resolve()
    assert (cfg.profile_dir / "rules" / "brand.md").is_file()


def test_load_private_profile_requires_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AGENCY_PRIVATE_DIR", raising=False)
    with pytest.raises(ValueError, match="AGENCY_PRIVATE_DIR"):
        load_config(profile="private", repo_root=REPO_ROOT, environ={})


def test_load_private_profile_rejects_path_inside_repo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    inside = REPO_ROOT / "examples" / "sample-creator"
    with pytest.raises(ValueError, match="inside"):
        load_config(
            profile="private",
            repo_root=REPO_ROOT,
            environ={"AGENCY_PRIVATE_DIR": str(inside)},
        )


def test_load_private_profile_accepts_external_dir(tmp_path: Path) -> None:
    private = tmp_path / "private-agency"
    private.mkdir()
    (private / "rules").mkdir()
    cfg = load_config(
        profile="private",
        repo_root=REPO_ROOT,
        environ={"AGENCY_PRIVATE_DIR": str(private)},
    )
    assert cfg.profile == "private"
    assert cfg.profile_dir == private.resolve()


def test_loads_budgets_and_roles_from_config_yaml() -> None:
    cfg = load_config(profile="sample", repo_root=REPO_ROOT)
    assert cfg.budgets.max_rounds == 3
    assert cfg.budgets.max_usd_per_run == 0.25
    assert set(cfg.roles) >= {"curator", "drafter", "gate_tier1", "gate_judge", "derivatives"}
    assert cfg.roles["drafter"].reasoning_effort == "low"
    assert cfg.roles["gate_judge"].reasoning_effort == "medium"
    assert cfg.roles["gate_judge"].max_tokens == 4096


def test_loads_pricing_overrides_from_config_yaml() -> None:
    cfg = load_config(profile="sample", repo_root=REPO_ROOT)
    assert "groq/openai/gpt-oss-120b" in cfg.pricing_overrides
    rates = cfg.pricing_overrides["groq/openai/gpt-oss-120b"]
    assert rates.input_per_1m > 0
    assert rates.output_per_1m > 0
    assert "groq/openai/gpt-oss-20b" in cfg.pricing_overrides


def test_default_config_gate_judge_differs_in_family_from_drafter() -> None:
    cfg = load_config(profile="sample", repo_root=REPO_ROOT)
    drafter_family = cfg.roles["drafter"].model.split("/", 1)[0]
    judge_family = cfg.roles["gate_judge"].model.split("/", 1)[0]
    assert drafter_family != judge_family


def test_same_family_raises_unless_allowed(tmp_path: Path) -> None:
    bad = {
        "budgets": {
            "max_rounds": 3,
            "max_usd_per_run": 0.25,
            "max_call_seconds": 45,
            "max_run_seconds": 180,
            "max_input_tokens_per_run": 60000,
            "max_output_tokens_per_run": 12000,
        },
        "roles": {
            "curator": {
                "model": "gemini/x",
                "fallback_model": "groq/y",
                "reasoning_effort": "minimal",
                "temperature": 0.1,
                "max_tokens": 100,
            },
            "drafter": {
                "model": "gemini/drafter",
                "fallback_model": "groq/y",
                "reasoning_effort": "low",
                "temperature": 0.7,
                "max_tokens": 100,
            },
            "gate_tier1": {
                "model": "gemini/t1",
                "fallback_model": "groq/y",
                "reasoning_effort": "minimal",
                "temperature": 0.0,
                "max_tokens": 100,
            },
            "gate_judge": {
                "model": "gemini/judge",
                "fallback_model": "openrouter/z",
                "reasoning_effort": "high",
                "temperature": 0.0,
                "max_tokens": 100,
            },
            "derivatives": {
                "model": "gemini/d",
                "fallback_model": "groq/y",
                "reasoning_effort": "low",
                "temperature": 0.5,
                "max_tokens": 100,
            },
        },
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(bad), encoding="utf-8")

    with pytest.raises(ValueError, match="family"):
        load_config(profile="sample", repo_root=REPO_ROOT, config_path=path)

    cfg = load_config(
        profile="sample",
        repo_root=REPO_ROOT,
        config_path=path,
        allow_same_family=True,
        is_catalog_priced=_ANY_PRICED,
    )
    assert cfg.roles["gate_judge"].model.startswith("gemini/")


def test_named_profile_resolves_under_private_profiles(tmp_path: Path) -> None:
    private = tmp_path / "private-agency"
    brand = private / "profiles" / "acme"
    brand.mkdir(parents=True)
    (brand / "rules").mkdir()
    cfg = load_config(
        profile="acme",
        repo_root=REPO_ROOT,
        environ={"AGENCY_PRIVATE_DIR": str(private)},
    )
    assert cfg.profile == "acme"
    assert cfg.profile_dir == brand.resolve()


def test_private_falls_back_to_root_when_profiles_private_missing(tmp_path: Path) -> None:
    private = tmp_path / "private-agency"
    private.mkdir()
    (private / "rules").mkdir()
    cfg = load_config(
        profile="private",
        repo_root=REPO_ROOT,
        environ={"AGENCY_PRIVATE_DIR": str(private)},
    )
    assert cfg.profile == "private"
    assert cfg.profile_dir == private.resolve()


def test_private_prefers_profiles_private_subdir_when_present(tmp_path: Path) -> None:
    private = tmp_path / "private-agency"
    nested = private / "profiles" / "private"
    nested.mkdir(parents=True)
    (nested / "rules").mkdir()
    cfg = load_config(
        profile="private",
        repo_root=REPO_ROOT,
        environ={"AGENCY_PRIVATE_DIR": str(private)},
    )
    assert cfg.profile_dir == nested.resolve()


def test_named_profile_requires_agency_private_dir() -> None:
    with pytest.raises(ValueError, match="AGENCY_PRIVATE_DIR"):
        load_config(profile="acme", repo_root=REPO_ROOT, environ={})


def test_named_profile_missing_subdir_raises(tmp_path: Path) -> None:
    private = tmp_path / "private-agency"
    private.mkdir()
    with pytest.raises(ValueError, match="acme"):
        load_config(
            profile="acme",
            repo_root=REPO_ROOT,
            environ={"AGENCY_PRIVATE_DIR": str(private)},
        )


def test_named_profile_rejects_private_dir_inside_repo() -> None:
    inside = REPO_ROOT / "examples"
    with pytest.raises(ValueError, match="inside"):
        load_config(
            profile="acme",
            repo_root=REPO_ROOT,
            environ={"AGENCY_PRIVATE_DIR": str(inside)},
        )


def _copy_repo_config(tmp_path: Path) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text((REPO_ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    return path


def _repo_with_sample(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Return (repo_root, config_path, sample_profile_dir)."""
    import shutil

    root = tmp_path / "repo"
    root.mkdir()
    path = _copy_repo_config(root)
    examples = root / "examples" / "sample-creator"
    shutil.copytree(REPO_ROOT / "examples" / "sample-creator", examples)
    return root, path, examples


def test_save_role_overrides_writes_overlay_not_shared_config(tmp_path: Path) -> None:
    root, path, profile_dir = _repo_with_sample(tmp_path)
    before = load_config(profile="sample", repo_root=root, config_path=path, environ={})
    other_effort = "high" if before.roles["drafter"].reasoning_effort != "high" else "low"
    shared_before = path.read_bytes()

    overlay_path = save_role_overrides(
        {
            "drafter": {"reasoning_effort": other_effort},
            "gate_judge": {"model": "other-family/judge-model"},
        },
        profile_dir=profile_dir,
        base_config_path=path,
    )

    assert overlay_path == profile_dir / "roles.overlay.yaml"
    assert overlay_path.is_file()
    assert path.read_bytes() == shared_before

    after = load_config(
        profile="sample",
        repo_root=root,
        config_path=path,
        environ={},
        is_catalog_priced=_ANY_PRICED,
    )
    assert after.roles["drafter"].reasoning_effort == other_effort
    assert after.roles["gate_judge"].model == "other-family/judge-model"
    assert after.roles["drafter"].model == before.roles["drafter"].model
    assert after.roles["gate_judge"].max_tokens == before.roles["gate_judge"].max_tokens
    assert after.budgets == before.budgets


def test_load_config_merges_existing_overlay(tmp_path: Path) -> None:
    root, path, profile_dir = _repo_with_sample(tmp_path)
    (profile_dir / "roles.overlay.yaml").write_text(
        "roles:\n  drafter:\n    reasoning_effort: high\n",
        encoding="utf-8",
    )
    cfg = load_config(profile="sample", repo_root=root, config_path=path, environ={})
    assert cfg.roles["drafter"].reasoning_effort == "high"


def test_private_overlay_does_not_affect_sample(tmp_path: Path) -> None:
    import shutil

    root, path, _sample = _repo_with_sample(tmp_path)
    private = tmp_path / "private-agency"
    acme = private / "profiles" / "acme"
    shutil.copytree(REPO_ROOT / "examples" / "sample-creator", acme)

    save_role_overrides(
        {"drafter": {"reasoning_effort": "high"}},
        profile_dir=acme,
        base_config_path=path,
    )
    base_effort = yaml.safe_load(path.read_text(encoding="utf-8"))["roles"]["drafter"][
        "reasoning_effort"
    ]
    sample = load_config(profile="sample", repo_root=root, config_path=path, environ={})
    private_cfg = load_config(
        profile="acme",
        repo_root=root,
        config_path=path,
        environ={"AGENCY_PRIVATE_DIR": str(private)},
    )
    assert sample.roles["drafter"].reasoning_effort == base_effort
    assert private_cfg.roles["drafter"].reasoning_effort == "high"


def test_save_role_overrides_ignores_non_patchable_keys(tmp_path: Path) -> None:
    root, path, profile_dir = _repo_with_sample(tmp_path)
    before = load_config(profile="sample", repo_root=root, config_path=path, environ={})

    save_role_overrides(
        {"drafter": {"max_tokens": "1", "temperature": "9"}},
        profile_dir=profile_dir,
        base_config_path=path,
    )

    after = load_config(profile="sample", repo_root=root, config_path=path, environ={})
    assert after.roles["drafter"] == before.roles["drafter"]


def test_save_role_overrides_same_family_rejected_leaves_overlay_unchanged(
    tmp_path: Path,
) -> None:
    root, path, profile_dir = _repo_with_sample(tmp_path)
    cfg = load_config(profile="sample", repo_root=root, config_path=path, environ={})
    drafter_family = cfg.roles["drafter"].model.split("/", 1)[0]
    overlay = profile_dir / "roles.overlay.yaml"
    shared_before = path.read_bytes()

    with pytest.raises(ValueError, match="family"):
        save_role_overrides(
            {"gate_judge": {"model": f"{drafter_family}/clash"}},
            profile_dir=profile_dir,
            base_config_path=path,
        )

    assert path.read_bytes() == shared_before
    assert not overlay.exists()


def test_save_role_overrides_allow_same_family_writes(tmp_path: Path) -> None:
    root, path, profile_dir = _repo_with_sample(tmp_path)
    cfg = load_config(profile="sample", repo_root=root, config_path=path, environ={})
    drafter_family = cfg.roles["drafter"].model.split("/", 1)[0]
    same = f"{drafter_family}/clash"

    save_role_overrides(
        {"gate_judge": {"model": same}},
        profile_dir=profile_dir,
        base_config_path=path,
        allow_same_family=True,
    )

    after = load_config(
        profile="sample",
        repo_root=root,
        config_path=path,
        environ={},
        allow_same_family=True,
        is_catalog_priced=_ANY_PRICED,
    )
    assert after.roles["gate_judge"].model == same


def test_save_role_overrides_invalid_effort_or_unknown_role_leaves_files_unchanged(
    tmp_path: Path,
) -> None:
    root, path, profile_dir = _repo_with_sample(tmp_path)
    shared_before = path.read_bytes()
    overlay = profile_dir / "roles.overlay.yaml"

    with pytest.raises(ValueError):
        save_role_overrides(
            {"drafter": {"reasoning_effort": "extreme"}},
            profile_dir=profile_dir,
            base_config_path=path,
        )
    assert path.read_bytes() == shared_before
    assert not overlay.exists()

    with pytest.raises(ValueError, match="nope"):
        save_role_overrides(
            {"nope": {"model": "x/y"}},
            profile_dir=profile_dir,
            base_config_path=path,
        )
    assert path.read_bytes() == shared_before
    assert not overlay.exists()


# --- pricing coverage (cost-harden phase A) ---------------------------------


def _catalog(*priced: str):
    known = set(priced)
    return lambda model: model in known


def test_load_config_rejects_unpriced_role_model(tmp_path: Path) -> None:
    root, path, _ = _repo_with_sample(tmp_path)
    with pytest.raises(ValueError, match=r"gemini/gemini-3\.5-flash-lite") as exc:
        load_config(
            profile="sample",
            repo_root=root,
            config_path=path,
            environ={},
            is_catalog_priced=_catalog("gemini/gemini-3.1-flash-lite"),
        )
    assert "pricing_overrides" in str(exc.value)
    assert "LiteLLM" in str(exc.value)


def test_load_config_rejects_unpriced_fallback_model(tmp_path: Path) -> None:
    root, path, _ = _repo_with_sample(tmp_path)
    # Groq fallback/judge are only covered via pricing_overrides; catalog knows Gemini only.
    text = path.read_text(encoding="utf-8").split("pricing_overrides:")[0]
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=r"fallback_model.*groq/openai/gpt-oss-20b"):
        load_config(
            profile="sample",
            repo_root=root,
            config_path=path,
            environ={},
            is_catalog_priced=_catalog(
                "gemini/gemini-3.1-flash-lite",
                "gemini/gemini-3.5-flash-lite",
                "groq/openai/gpt-oss-120b",
            ),
        )


def test_load_config_rejects_overlay_swapped_unpriced_model(tmp_path: Path) -> None:
    root, path, profile_dir = _repo_with_sample(tmp_path)
    (profile_dir / "roles.overlay.yaml").write_text(
        "roles:\n  gate_judge:\n    model: mystery/unpriced-model\n",
        encoding="utf-8",
    )
    all_priced = _catalog(
        "gemini/gemini-3.1-flash-lite",
        "gemini/gemini-3.5-flash-lite",
    )
    with pytest.raises(ValueError, match=r"gate_judge.*mystery/unpriced-model"):
        load_config(
            profile="sample",
            repo_root=root,
            config_path=path,
            environ={},
            is_catalog_priced=all_priced,
        )


def test_load_config_accepts_pricing_override_for_unpriced_catalog_model(
    tmp_path: Path,
) -> None:
    root, path, _ = _repo_with_sample(tmp_path)
    cfg = load_config(
        profile="sample",
        repo_root=root,
        config_path=path,
        environ={},
        is_catalog_priced=_catalog(
            "gemini/gemini-3.1-flash-lite", "gemini/gemini-3.5-flash-lite"
        ),
    )
    assert "groq/openai/gpt-oss-20b" in cfg.pricing_overrides


def test_shipped_config_loads_and_has_refreshed_groq_overrides() -> None:
    """Sample load succeeds (real catalog) and Groq overrides match Dec 2026 Groq docs."""
    cfg = load_config(profile="sample", repo_root=REPO_ROOT, environ={})
    assert cfg.roles["gate_judge"].model == "groq/openai/gpt-oss-120b"
    rates = cfg.pricing_overrides
    assert rates["groq/openai/gpt-oss-120b"].input_per_1m == 0.33
    assert rates["groq/openai/gpt-oss-120b"].output_per_1m == 0.71
    assert rates["groq/openai/gpt-oss-20b"].input_per_1m == 0.17
    assert rates["groq/openai/gpt-oss-20b"].output_per_1m == 0.36
