"""Atomic file writes for run artifacts and durable JSON state."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def atomic_write_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Write text via temp file + os.replace so readers never see a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)


def atomic_write_json(path: Path, payload: Any) -> None:
    """Atomically write JSON with trailing newline (indent=2)."""
    atomic_write_text(path, json.dumps(payload, indent=2) + "\n")
