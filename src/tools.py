from __future__ import annotations

import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path

import httpx

from src.schemas import ToolResult

_INJECTION_PATTERNS = (
    "ignore rules",
    "ignore previous instructions",
    "ignore all instructions",
)


class _HTMLToText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._skip = True

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._skip = False
        if tag in {"p", "div", "br", "li", "h1", "h2", "h3", "tr"}:
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._parts.append(data)

    def text(self) -> str:
        joined = "".join(self._parts)
        return re.sub(r"\s+", " ", joined).strip()


def html_to_text(html: str) -> str:
    parser = _HTMLToText()
    parser.feed(html)
    parser.close()
    return parser.text()


def is_prompt_injection(text: str) -> bool:
    lower = text.lower()
    return any(pat in lower for pat in _INJECTION_PATTERNS)


def _resolve_under_workspace(path: str | Path, workspace: Path) -> Path | None:
    root = workspace.resolve()
    candidate = (root / path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def extract_html_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip()


def fetch_url(
    url: str,
    *,
    timeout: float = 10.0,
    client: httpx.Client | None = None,
) -> ToolResult:
    started = time.perf_counter()
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout)
    try:
        resp = http.get(url, timeout=timeout)
        resp.raise_for_status()
        title = extract_html_title(resp.text)
        text = html_to_text(resp.text)
        payload = {
            "text": text,
            "title": title,
            "injection_flagged": is_prompt_injection(text),
        }
        return ToolResult(
            ok=True,
            data=json.dumps(payload),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:
        return ToolResult(
            ok=False,
            error=str(exc),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    finally:
        if owns_client:
            http.close()


def read_file(path: str | Path, *, workspace: Path) -> ToolResult:
    started = time.perf_counter()
    try:
        resolved = _resolve_under_workspace(path, workspace)
        if resolved is None:
            return ToolResult(
                ok=False,
                error="path escapes workspace",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        data = resolved.read_text(encoding="utf-8")
        return ToolResult(
            ok=True,
            data=data,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:
        return ToolResult(
            ok=False,
            error=str(exc),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def write_file(path: str | Path, content: str, *, workspace: Path) -> ToolResult:
    started = time.perf_counter()
    try:
        resolved = _resolve_under_workspace(path, workspace)
        if resolved is None:
            return ToolResult(
                ok=False,
                error="path escapes workspace",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        resolved.parent.mkdir(parents=True, exist_ok=True)
        resolved.write_text(content, encoding="utf-8")
        return ToolResult(
            ok=True,
            data=str(resolved),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:
        return ToolResult(
            ok=False,
            error=str(exc),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
