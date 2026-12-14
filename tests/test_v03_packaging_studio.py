from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from src import studio
from src.runtime_paths import demo_runs_dir, resource_root
from src.studio import StudioError, build_studio_plan, run_studio

REPO = Path(__file__).resolve().parents[1]


def test_wheel_force_includes_source_of_truth_demo_resources() -> None:
    data = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["version"] == "0.3.0"
    included = data["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert included == {
        "config.yaml": "src/_resources/config.yaml",
        "examples/demo": "src/_resources/examples/demo",
        "examples/sample-creator": "src/_resources/examples/sample-creator",
        "examples/sample-tech-educator": (
            "src/_resources/examples/sample-tech-educator"
        ),
    }


def test_resource_root_and_installed_demo_output(tmp_path: Path) -> None:
    package = tmp_path / "site-packages" / "src"
    package.mkdir(parents=True)
    root = resource_root(package)
    assert root == package.resolve() / "_resources"
    cwd = tmp_path / "empty"
    cwd.mkdir()
    assert demo_runs_dir(root, cwd) == cwd.resolve() / "runs"
    assert demo_runs_dir(REPO, cwd) == REPO / "runs"


def _clone(tmp_path: Path, *, deps: bool = True) -> Path:
    (tmp_path / "api").mkdir(parents=True)
    (tmp_path / "api" / "main.py").write_text("", encoding="utf-8")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text("{}", encoding="utf-8")
    if deps:
        (tmp_path / "web" / "node_modules").mkdir()
    return tmp_path


def test_studio_plan_localhost_ports_and_env(tmp_path: Path) -> None:
    plan = build_studio_plan(
        _clone(tmp_path),
        api_port=8123,
        web_port=3123,
        python="/venv/python",
        npm="/usr/bin/npm",
        environ={"PATH": "/usr/bin"},
    )
    assert plan.api_command[:3] == ["/venv/python", "-m", "uvicorn"]
    assert "127.0.0.1" in plan.api_command and "8123" in plan.api_command
    assert plan.web_command[:3] == ["/usr/bin/npm", "run", "dev"]
    assert "127.0.0.1" in plan.web_command and "3123" in plan.web_command
    assert plan.api_env["AGENCY_STUDIO_ORIGIN"] == "http://localhost:3123"
    assert plan.web_env["NEXT_PUBLIC_API_URL"] == "http://localhost:8123"


def test_studio_actionable_prerequisite_errors(tmp_path: Path) -> None:
    with pytest.raises(StudioError, match="clone-only"):
        build_studio_plan(tmp_path, npm="/usr/bin/npm")
    clone = _clone(tmp_path / "clone", deps=False)
    with pytest.raises(StudioError, match="npm ci"):
        build_studio_plan(clone, npm="/usr/bin/npm")
    with pytest.raises(StudioError, match="must differ"):
        build_studio_plan(clone, api_port=3000, web_port=3000, npm="/usr/bin/npm")


class _FakeProcess:
    def __init__(self, code: int | None) -> None:
        self.code = code
        self.pid = 123

    def poll(self) -> int | None:
        return self.code


def test_studio_cleans_up_when_child_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = build_studio_plan(_clone(tmp_path), npm="/usr/bin/npm", environ={})
    processes = [_FakeProcess(3), _FakeProcess(None)]
    cleaned: list[object] = []
    monkeypatch.setattr(studio, "_terminate", cleaned.append)
    calls = iter(processes)
    assert (
        run_studio(plan, popen=lambda *a, **k: next(calls), sleep=lambda _: None) == 3
    )
    assert cleaned == list(reversed(processes))


def test_studio_ctrl_c_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = build_studio_plan(_clone(tmp_path), npm="/usr/bin/npm", environ={})
    processes = [_FakeProcess(None), _FakeProcess(None)]
    cleaned: list[object] = []
    monkeypatch.setattr(studio, "_terminate", cleaned.append)
    calls = iter(processes)

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    assert run_studio(plan, popen=lambda *a, **k: next(calls), sleep=interrupt) == 0
    assert cleaned == list(reversed(processes))
