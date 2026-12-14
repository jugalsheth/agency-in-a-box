"""One-command local Studio launcher for a repository clone."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class StudioError(RuntimeError):
    pass


@dataclass(frozen=True)
class StudioPlan:
    root: Path
    api_command: list[str]
    web_command: list[str]
    api_env: dict[str, str]
    web_env: dict[str, str]
    api_url: str
    web_url: str


def build_studio_plan(
    root: Path,
    *,
    api_port: int = 8000,
    web_port: int = 3000,
    python: str | None = None,
    npm: str | None = None,
    environ: dict[str, str] | None = None,
) -> StudioPlan:
    root = root.resolve()
    for label, port in (("API", api_port), ("web", web_port)):
        if not 1 <= port <= 65535:
            raise StudioError(f"{label} port must be between 1 and 65535")
    if api_port == web_port:
        raise StudioError("API and web ports must differ")
    if (
        not (root / "api" / "main.py").is_file()
        or not (root / "web" / "package.json").is_file()
    ):
        raise StudioError(
            "Studio is clone-only: run `uv run agency studio` from an "
            "agency-in-a-box checkout (the installed demo does not bundle "
            "the Next.js app)"
        )
    npm_path = npm or shutil.which("npm")
    if not npm_path:
        raise StudioError("npm not found; install Node 22+ and run `cd web && npm ci`")
    if not (root / "web" / "node_modules").is_dir():
        raise StudioError(
            "Studio dependencies are not installed; run `cd web && npm ci` once, "
            "then retry `uv run agency studio`"
        )

    base_env = dict(os.environ if environ is None else environ)
    api_url = f"http://localhost:{api_port}"
    web_url = f"http://localhost:{web_port}"
    api_env = {**base_env, "AGENCY_STUDIO_ORIGIN": web_url}
    web_env = {**base_env, "NEXT_PUBLIC_API_URL": api_url}
    return StudioPlan(
        root=root,
        api_command=[
            python or sys.executable,
            "-m",
            "uvicorn",
            "api.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(api_port),
        ],
        web_command=[
            npm_path,
            "run",
            "dev",
            "--",
            "--hostname",
            "127.0.0.1",
            "--port",
            str(web_port),
        ],
        api_env=api_env,
        web_env=web_env,
        api_url=api_url,
        web_url=web_url,
    )


def _terminate(process: subprocess.Popen[bytes], timeout: float = 5.0) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except (ProcessLookupError, PermissionError):
        process.terminate()
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except (ProcessLookupError, PermissionError):
            process.kill()
        process.wait()


def run_studio(
    plan: StudioPlan,
    *,
    popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run API and web until Ctrl-C or either process exits; always clean up."""
    kwargs: dict[str, object] = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    processes: list[subprocess.Popen[bytes]] = []
    try:
        processes.append(
            popen(plan.api_command, cwd=plan.root, env=plan.api_env, **kwargs)
        )
        processes.append(
            popen(
                plan.web_command,
                cwd=plan.root / "web",
                env=plan.web_env,
                **kwargs,
            )
        )
        while True:
            for process in processes:
                code = process.poll()
                if code is not None:
                    return int(code or 1)
            sleep(0.2)
    except KeyboardInterrupt:
        return 0
    finally:
        for process in reversed(processes):
            _terminate(process)
