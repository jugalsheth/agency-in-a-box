from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from src.cli import app
from src.derivatives import check_claim_fidelity, generate_derivatives
from src.schemas import ContentBrief, DerivativePack, RunState, SourceItem

REPO_ROOT = Path(__file__).resolve().parents[1]


def _brief() -> ContentBrief:
    return ContentBrief(
        topic="easy walks",
        format_type="walking_reel",
        angle="keep it simple",
        target_word_min=80,
        target_word_max=140,
        sources=[
            SourceItem(
                id="S1",
                url="https://example.test/walks",
                title="Easy walks",
                verified_facts=["Easy pace."],
                raw_excerpt="Easy pace.",
            )
        ],
    )


class _Recorder:
    def __init__(self, pack: DerivativePack) -> None:
        self.pack = pack
        self.role: str | None = None
        self.response_format: type | None = None
        self.tools: object = "unset"

    def complete(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        response_format: type | None = None,
        tools: object = None,
        step: str = "complete",
    ) -> object:
        self.role = role
        self.response_format = response_format
        self.tools = tools
        self.step = step
        self.messages = messages
        return type("Resp", (), {"parsed": self.pack})()


def _pack() -> DerivativePack:
    return DerivativePack(
        linkedin_stub="Walk 20 minutes and keep it easy.",
        hook_1="Easy pace.",
        hook_2="Just walk.",
        hook_3="Keep it simple.",
    )


def test_generate_calls_derivatives_role_with_strict_schema_and_no_tools() -> None:
    client = _Recorder(_pack())
    generate_derivatives("Walk 20 minutes at an easy pace.", _brief(), client)
    assert client.role == "derivatives"
    assert client.response_format is DerivativePack
    assert client.tools is None


def test_pack_has_stub_and_three_hooks() -> None:
    expected = _pack()
    client = _Recorder(expected)
    pack = generate_derivatives("Walk 20 minutes at an easy pace.", _brief(), client)
    assert pack.linkedin_stub == expected.linkedin_stub
    assert pack.hook_1 == expected.hook_1
    assert pack.hook_2 == expected.hook_2
    assert pack.hook_3 == expected.hook_3
    assert all(part.strip() for part in (pack.linkedin_stub, pack.hook_1, pack.hook_2, pack.hook_3))


def test_claim_fidelity_passes_when_claims_preserved() -> None:
    pack = DerivativePack(
        linkedin_stub="Walk 20 minutes and keep it easy.",
        hook_1="Easy pace.",
        hook_2="Just walk.",
        hook_3="Keep it simple.",
    )
    result = check_claim_fidelity("Walk 20 minutes at an easy pace.", pack)
    assert result.passed is True
    assert result.novel_claims == []
    assert result.missing_claims == []


def test_claim_fidelity_equates_spelled_and_digit_minutes() -> None:
    pack = DerivativePack(
        linkedin_stub="Keep a twenty-minute easy walk near home.",
        hook_1="Try a 20-minute loop tonight.",
        hook_2="Talk while you walk.",
        hook_3="One calm loop.",
    )
    result = check_claim_fidelity(
        "Keep a twenty-minute easy walk near home.",
        pack,
    )
    assert result.passed is True
    assert result.novel_claims == []

    bad = DerivativePack(
        linkedin_stub="Keep a twenty-minute easy walk. This cuts injury risk by 40%.",
        hook_1="Try a 20-minute loop tonight.",
        hook_2="Talk while you walk.",
        hook_3="One calm loop.",
    )
    rejected = check_claim_fidelity(
        "Keep a twenty-minute easy walk near home.",
        bad,
    )
    assert rejected.passed is False
    assert "40%" in rejected.novel_claims


def test_claim_fidelity_rejects_novel_claim_e10() -> None:
    pack = DerivativePack(
        linkedin_stub="Walk at an easy pace. This cuts injury risk by 40%.",
        hook_1="Easy pace.",
        hook_2="Talk while you walk.",
        hook_3="One calm loop.",
    )
    result = check_claim_fidelity(
        "Walk at an easy pace and talk in full sentences.",
        pack,
    )
    assert result.passed is False
    assert "40%" in result.novel_claims


def test_claim_fidelity_rejects_dropped_source_claim() -> None:
    pack = DerivativePack(
        linkedin_stub="Walk at an easy pace.",
        hook_1="Easy.",
        hook_2="Walk.",
        hook_3="Pace.",
    )
    result = check_claim_fidelity("Walk 20 minutes at an easy pace.", pack)
    assert result.passed is False
    assert "20" in result.missing_claims


def _state(
    tmp_path: Path,
    run_id: str,
    *,
    status: str,
    draft: str,
    profile: str = "sample",
) -> None:
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    state = RunState(
        run_id=run_id,
        profile=profile,
        status=status,  # type: ignore[arg-type]
        created_at=now,
        updated_at=now,
        raw_prompt="easy walks",
        brief=_brief(),
        final_draft=draft,
    )
    run_dir = tmp_path / "runs" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "state.json").write_text(state.model_dump_json(), encoding="utf-8")


def test_derive_client_loads_run_profile_not_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from src.cli import _derive_client
    from src.config import load_config

    shutil.copy(REPO_ROOT / "config.yaml", tmp_path / "config.yaml")
    _state(
        tmp_path,
        "run_brand",
        status="APPROVED",
        draft="Walk at an easy pace.",
        profile="acme-fit",
    )
    seen: dict[str, str] = {}

    def fake_load_config(*, profile: str, repo_root: Path, **kwargs: object):
        seen["profile"] = profile
        return load_config(profile="sample", repo_root=REPO_ROOT)

    class FakeClient:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

    monkeypatch.setattr("src.cli.load_config", fake_load_config)
    monkeypatch.setattr("src.cli.ModelClient", FakeClient)
    _derive_client(tmp_path, "run_brand")
    assert seen["profile"] == "acme-fit"


def test_cli_derive_requires_approval_and_exits_nonzero_on_bad_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutil.copy(REPO_ROOT / "config.yaml", tmp_path / "config.yaml")
    sample_src = REPO_ROOT / "examples" / "sample-creator"
    shutil.copytree(sample_src, tmp_path / "examples" / "sample-creator")
    monkeypatch.setattr("src.cli._repo_root", lambda: tmp_path)
    runner = CliRunner()

    _state(tmp_path, "run_draft", status="DRAFTING", draft="Walk at an easy pace.")
    refused = runner.invoke(app, ["derive", "run_draft"])
    assert refused.exit_code != 0
    assert not (tmp_path / "runs" / "run_draft" / "derivatives.json").exists()

    def fake_generate(draft: str, brief: ContentBrief, client: object) -> DerivativePack:
        return DerivativePack(
            linkedin_stub="Walk at an easy pace. This cuts injury risk by 40%.",
            hook_1="Easy pace.",
            hook_2="Talk while you walk.",
            hook_3="One calm loop.",
        )

    monkeypatch.setattr("src.cli.generate_derivatives", fake_generate)
    _state(
        tmp_path,
        "run_bad",
        status="APPROVED",
        draft="Walk at an easy pace and talk in full sentences.",
    )
    bad = runner.invoke(app, ["derive", "run_bad"])
    assert bad.exit_code == 1, bad.stdout + bad.stderr
    written = (tmp_path / "runs" / "run_bad" / "derivatives.json").read_text(encoding="utf-8")
    assert "40%" in written
