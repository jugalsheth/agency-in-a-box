from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

CostSource = Literal["litellm", "override", "cost_per_token", "unknown", "error"]


class TraceRecord(BaseModel):
    timestamp: str
    run_id: str
    step: str
    role: str
    model: str
    reasoning_effort: str
    input_tokens: int
    cached_tokens: int
    thinking_tokens: int
    output_tokens: int
    usd_cost: float
    latency_ms: int
    ok: bool
    error: str | None = None
    cost_source: CostSource | None = None


class TraceLedger:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def append(self, record: TraceRecord) -> None:
        line = record.model_dump_json()
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
