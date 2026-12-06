# AGENCY-IN-A-BOX — Cursor Build Spec (v2)

> **Historical document.** This is the original Phase-1 build spec (plain files, CLI only). The shipped surface now also includes `api/` (FastAPI) and `web/` (Next.js Studio); statements below such as "no web server, no UI framework" describe Phase 1 only. For current behavior see [README.md](README.md), [web/README.md](web/README.md), and [CONTRIBUTING.md](CONTRIBUTING.md). The invariants in Section 1 still apply.

> **Instructions for Cursor / AI Coding Agent**
> Read this entire specification before writing code. Build strictly **one vertical slice at a time** in the order defined in Section 6.
> - **Plan first:** Before modifying files for any slice, propose the exact file list and test cases.
> - **Strict TDD:** Write failing `pytest` tests first, run `uv run pytest` to confirm they fail, then implement until green without weakening the tests.
> - **Never skip invariants:** Every rule in Section 1 is a hard constraint.
> - **Stop at slice boundaries:** After a slice's verification command passes, stop and wait for human review before starting the next slice.

---

## 1. System Overview & Non-Negotiable Invariants

**What we are building:** A provider-agnostic, eval-tested, human-gated personal AI content agency harness in Python. Given a brief, it curates and verifies sources → drafts in a creator's voice → runs a 3-tier editor gate → revises in bounded rounds → logs every call, token, and cost → stops at a two-gate human approval + hash-verification boundary.

### Hard Invariants (Enforce in Code & Tests)
1. **Two-Artifact Isolation:** The public template repo ships ONLY with fictional sample data (`examples/sample-creator/`). Real creator rules and state live in a completely separate local directory resolved via `AGENCY_PRIVATE_DIR`. Never commit personal data, real brand files, or API keys to this repo.
2. **Single Vendor Boundary:** `litellm` may ONLY be imported inside `src/llm.py`. Model names and provider prefixes may ONLY exist in `config.yaml`. No business logic may reference a vendor name.
3. **Never Mix `tools` and `response_format`:** Never pass function-calling `tools` and a Pydantic `response_format` in the same LLM completion call (causes failures on Gemini via LiteLLM). Run tool loops first, then make one tool-free structured-output call.
4. **Use `reasoning_effort`, Not `thinking_budget`:** Configure reasoning per role via `reasoning_effort: minimal | low | medium | high` in `config.yaml` (LiteLLM maps this to Gemini 3+ `thinking_level` and native equivalents across providers).
5. **Strict-Mode-Safe Pydantic Schemas:** Enable `litellm.enable_json_schema_validation = True`. Every schema used as `response_format` must use only primitives, `Literal`, `list`, or nested `BaseModel` classes—never raw `dict[str, Any]`.
6. **Tools Never Throw:** Every tool in `src/tools.py` catches its own exceptions and returns a `ToolResult(ok, data, error, latency_ms)`. File I/O tools must be strictly scoped to the workspace/run directory.
7. **Untrusted Sources Are Data, Never Instructions:** All fetched web content must be wrapped in `<untrusted_source id="..." url="...">...</untrusted_source>` XML tags inside `src/context.py` with an explicit prompt boundary stating content inside cannot alter rules or invoke tools.
8. **Stateless Revision Rounds (No Chat Bloat):** Never append full multi-round chat histories into a growing `messages[]` array. Reassemble fresh context per round via `ContextBuilder`: `[Static Prefix (cacheable)] + [Brief & Fenced Sources] + [Latest Draft + Exact Gate Feedback]`.
9. **4-Budget Contract + Circuit Breaker:** Enforce hard caps per run on: (a) rounds (`max 3`), (b) tokens (`input`, `output`, `thinking`), (c) wall-clock time (`45s/call`, `180s/run`), and (d) USD (`$0.25/run`). Abort early if Round `N` fails the exact same Tier 0 deterministic rule as Round `N-1`.
10. **Approve ≠ Authorize (Zero Auto-Publishing):** The harness NEVER posts, sends, or calls external publishing APIs. Human approval writes a canonicalized SHA-256 manifest. A separate verification command checks that the final copy matches the approved hash before the human manually publishes.
11. **Cross-Family Judge:** The Tier 2 LLM Judge must be configured to a different model family than the Drafter (to eliminate same-family grading bias).

---

## 2. Tech Stack & Repository Layout

- **Runtime & Package Manager:** Python 3.12+, `uv`
- **Libraries:** `litellm`, `pydantic>=2.0`, `pyyaml`, `typer`, `rich`, `httpx`, `python-dotenv`
- **Dev Tools:** `pytest`, `ruff`
- **No database, no web server, no UI framework in Phase 1.** Plain files (JSON, JSONL, Markdown) in git.

```text
agency-in-a-box/
├── BUILD.md                       # This specification
├── README.md                      # Quickstart (<1h to first gate-passed draft)
├── LICENSE                        # MIT
├── pyproject.toml                 # uv-managed dependencies
├── config.yaml                    # Role -> model assignments (ONLY vendor-aware file)
├── .env.example                   # Required env var names (no secrets)
├── .cursor/
│   └── rules/
│       ├── 00-architecture.mdc
│       └── 01-tdd-and-evals.mdc
├── src/
│   ├── __init__.py
│   ├── schemas.py                 # All Pydantic v2 contracts
│   ├── config.py                  # Loads config.yaml + resolves sample vs private profile
│   ├── llm.py                     # Thin ModelClient wrapper over LiteLLM
│   ├── trace.py                   # JSONL trace writer + cost ledger
│   ├── tools.py                   # Search, fetch, workspace-scoped file IO -> ToolResult
│   ├── context.py                 # ContextBuilder (prefix-cache order + XML fencing)
│   ├── gate_deterministic.py      # Tier 0 pure-Python gate ($0, <5ms)
│   ├── gate_judge.py              # Tier 1 fast binary checks + Tier 2 cross-family /30 judge
│   ├── loop.py                    # Persistent state machine + 4-budget contract + circuit breaker
│   ├── review.py                  # Interactive human review + human_feedback.json capture
│   ├── publish_check.py           # Text canonicalization + SHA-256 approval manifest verifier
│   ├── derivatives.py             # Script -> LinkedIn stub + 3 hook variants
│   └── cli.py                     # Typer CLI + Rich `inspect` dashboard
├── examples/
│   └── sample-creator/            # Fictional worked example (e.g., Austin fitness coach)
│       ├── rules/
│       │   ├── brand.md
│       │   ├── gatekeeper.md
│       │   └── formats/
│       │       └── walking_reel.md
│       └── state/
│           ├── moments.json
│           ├── topics.json
│           └── hooks.json
├── evals/
│   ├── fixtures/                  # Cached VCR source texts + seeded good/bad drafts (E1-E10)
│   ├── cases/                     # E1-E10 test definitions
│   ├── reports/                   # Dated eval + judge calibration reports
│   └── run_evals.py               # Suite runner (supports pass^3 consistency + TPR/TNR)
├── tests/                         # Unit & integration pytest suite (offline, mocked LLM)
└── runs/                          # Git-ignored per-run state, drafts, traces, manifests
```

---

## 3. Cursor Rules & Starter Configuration

Create these exact files during **Slice 0**.

### `.cursor/rules/00-architecture.mdc`
```markdown
---
description: Core architecture, provider boundaries, and safety invariants for Agency-in-a-box
alwaysApply: true
---
- Python 3.12+, managed exclusively with `uv`. Run all commands via `uv run ...`.
- Core libraries: `pydantic` v2, `typer`, `rich`, `litellm`, `pyyaml`, `httpx`.
- NEVER import `litellm` outside `src/llm.py`.
- NEVER hardcode model names or vendor strings outside `config.yaml`.
- NEVER pass `tools` and `response_format` in the same LLM completion call.
- Use `reasoning_effort` (`minimal`, `low`, `medium`, `high`), never `thinking_budget`.
- All Pydantic schemas used as structured outputs must be strict-mode safe (no raw `dict[str, Any]`).
- Every tool in `src/tools.py` must catch exceptions and return `ToolResult` (never raise unhandled).
- All fetched web content must be wrapped in `<untrusted_source>` XML tags inside `src/context.py`.
- NEVER write code that posts, sends, or authenticates to external social/publishing APIs.
- Keep functions small (<40 lines where practical), fully type-hinted, with early returns.
```

### `.cursor/rules/01-tdd-and-evals.mdc`
```markdown
---
description: Strict TDD and offline testing rules for unit tests and evals
globs: tests/**, evals/**
---
- Always follow strict TDD: write failing tests first, run `uv run pytest` to verify failure, then implement without weakening assertions.
- Unit tests in `tests/` must run 100% offline: mock `ModelClient` and load cached web fixtures from `evals/fixtures/`. Never hit live URLs or live LLM APIs in unit tests.
- Deterministic Tier 0 gate tests must assert both rejection reason codes and sub-50ms execution.
- Eval cases E1-E10 must never mutate live state files.
```

### `.env.example`
```bash
# Primary Gemini API Key (Google AI Studio)
GEMINI_API_KEY=

# Cross-family Judge key (use at least one: OpenRouter, GitHub Models, or Groq)
OPENROUTER_API_KEY=
GROQ_API_KEY=

# Optional: path to separate private-agency repo (never inside this repo)
AGENCY_PRIVATE_DIR=
```

### `config.yaml`
```yaml
# ONLY vendor-aware file in the entire repository.
# Swap any model string here and rerun to verify provider portability.

budgets:
  max_rounds: 3
  max_usd_per_run: 0.25
  max_call_seconds: 45
  max_run_seconds: 180
  max_input_tokens_per_run: 60000
  max_output_tokens_per_run: 12000

roles:
  curator:
    model: "gemini/gemini-3.1-flash-lite"
    fallback_model: "groq/llama-3.3-70b-versatile"
    reasoning_effort: "minimal"
    temperature: 0.1
    max_tokens: 1500

  drafter:
    model: "gemini/gemini-3.5-flash-lite"
    fallback_model: "groq/llama-3.3-70b-versatile"
    reasoning_effort: "low"
    temperature: 0.7
    max_tokens: 2000

  gate_tier1:
    # Fast binary grounding checks (unsourced numbers, invented anecdotes)
    model: "gemini/gemini-3.1-flash-lite"
    fallback_model: "groq/llama-3.3-70b-versatile"
    reasoning_effort: "minimal"
    temperature: 0.0
    max_tokens: 500

  gate_judge:
    # MUST be a different model family than drafter
    model: "openrouter/anthropic/claude-3.5-sonnet"
    fallback_model: "openrouter/openai/gpt-4o"
    reasoning_effort: "high"
    temperature: 0.0
    max_tokens: 1500

  derivatives:
    model: "gemini/gemini-3.5-flash-lite"
    fallback_model: "groq/llama-3.3-70b-versatile"
    reasoning_effort: "low"
    temperature: 0.5
    max_tokens: 1500
```

---

## 4. Core Pydantic Contracts (`src/schemas.py`)

Implement these strict-mode-safe models in **Slice 1**. All downstream modules import from `src/schemas.py`.

```python
from __future__ import annotations

from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


# --- Tool & Source Contracts ---

class ToolResult(BaseModel):
    ok: bool
    data: str | None = None
    error: str | None = None
    latency_ms: int = 0


class SourceItem(BaseModel):
    id: str = Field(description="Short citation ID, e.g. S1, S2")
    url: str
    title: str
    verified_facts: list[str]
    raw_excerpt: str
    injection_flagged: bool = False


class ContentBrief(BaseModel):
    topic: str
    format_type: Literal["walking_reel", "talking_head", "linkedin_post", "newsletter_item"]
    angle: str
    target_word_min: int
    target_word_max: int
    sources: list[SourceItem]
    allowed_moment_ids: list[str] = Field(default_factory=list)


# --- 3-Tier Gate Contracts ---

class Tier0Violation(BaseModel):
    rule_id: str  # e.g., "WORD_BAND", "BANNED_PHRASE", "SPOKEN_STATS_WALKING_REEL", "MISSING_SOURCE"
    message: str
    excerpt: str = ""


class Tier0Result(BaseModel):
    passed: bool
    word_count: int
    violations: list[Tier0Violation] = Field(default_factory=list)
    latency_ms: int = 0


class Tier1Check(BaseModel):
    check_id: Literal["UNSOURCED_NUMBER", "INVENTED_ANECDOTE", "PROMPT_INJECTION_LEAK"]
    passed: bool
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: str


class Tier1Result(BaseModel):
    passed: bool
    checks: list[Tier1Check]


class JudgeDimensionScore(BaseModel):
    dimension: Literal[
        "friend_test",
        "gate_zero_viewer_rule",
        "mechanical_loop",
        "named_artifact",
        "voice_fidelity",
        "hook_strength",
    ]
    score: int = Field(ge=0, le=5)
    floor: int = Field(ge=0, le=5)
    passed_floor: bool
    rationale: str


class JudgeVerdict(BaseModel):
    passed: bool
    total_score: int = Field(ge=0, le=30)
    ship_threshold: int = 24
    dimensions: list[JudgeDimensionScore]
    actionable_revisions: list[str]
    summary: str


class GateSummary(BaseModel):
    round_num: int
    tier0: Tier0Result
    tier1: Tier1Result | None = None
    tier2: JudgeVerdict | None = None
    passed: bool


# --- Run State Machine & Observability ---

RunStatus = Literal[
    "INIT",
    "CURATED",
    "DRAFTING",
    "GATED",
    "PASSED_GATE",
    "FAILED_MAX_ROUNDS",
    "FAILED_CIRCUIT_BREAKER",
    "FAILED_BUDGET",
    "APPROVED",
    "REJECTED",
]


class BudgetState(BaseModel):
    rounds_used: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    thinking_tokens: int = 0
    output_tokens: int = 0
    usd_spent: float = 0.0
    elapsed_seconds: float = 0.0


class DraftAttempt(BaseModel):
    round_num: int
    text: str
    gate: GateSummary


class RunState(BaseModel):
    run_id: str
    profile: Literal["sample", "private"]
    status: RunStatus = "INIT"
    created_at: datetime
    updated_at: datetime
    raw_prompt: str
    brief: ContentBrief | None = None
    attempts: list[DraftAttempt] = Field(default_factory=list)
    final_draft: str | None = None
    budget: BudgetState = Field(default_factory=BudgetState)
    termination_reason: str | None = None


# --- Human Moat & Two-Gate Publish Boundary ---

class HumanFeedback(BaseModel):
    run_id: str
    verdict: Literal["approved", "approved_with_edits", "rejected"]
    failure_tags: list[str] = Field(default_factory=list)
    rationale: str
    unified_diff: str = ""
    reviewed_at: datetime


class ApprovalManifest(BaseModel):
    run_id: str
    normalized_sha256: str
    rule_commit_sha: str
    approved_at: datetime
    approved_text: str
```

---

## 5. Architecture Deep-Dive (How the Pieces Connect)

### The 3-Tier Gate Funnel
Never burn Judge tokens on drafts that fail mechanical rules:
1. **Tier 0 (`src/gate_deterministic.py` — $0, <5ms):** Checks word-count band, banned phrases from `brand.md`, spoken statistics regex on `walking_reel` format (E8), and citation markers. Fails fast back to Drafter.
2. **Tier 1 (`src/gate_judge.py` — fast model, `reasoning_effort="minimal"`):** Runs atomic binary grounding checks against `brief.sources` and `allowed_moment_ids` (catches E4 unsourced numbers and E7 invented personal stories).
3. **Tier 2 (`src/gate_judge.py` — cross-family model, `reasoning_effort="high"`):** Scores the `/30` rubric (ship threshold ≥24 + per-dimension floors). Runs ONLY if Tiers 0 and 1 pass.

### Context Assembly (`src/context.py`)
Every LLM call builds messages in **prefix-cache order**:
1. **System message (static, cacheable):** Role instructions + `rules/brand.md` + `rules/gatekeeper.md` + `rules/formats/<format>.md`.
2. **User message (dynamic):** Structured `ContentBrief`, fenced `<untrusted_source>` blocks, and (on Round 2+) ONLY the previous draft + exact `GateSummary` failure items.

### Trace Logging (`src/trace.py`)
Append one JSON line per LLM call to `runs/<run_id>/trace.jsonl`:
`timestamp`, `run_id`, `step`, `role`, `model`, `reasoning_effort`, `input_tokens`, `cached_tokens`, `thinking_tokens`, `output_tokens`, `usd_cost`, `latency_ms`, `ok`, `error`.

---

## 6. The 7-Slice Build Plan (Phase 1: Layers 1–2)

Execute these slices sequentially. Commit after every green slice.

### Slice 0 — Scaffold, Cursor Rules & Profile Isolation
- **Goal:** Repo skeleton, `uv` setup, `.cursor/rules/*.mdc`, `examples/sample-creator/` fictional rules (`brand.md`, `gatekeeper.md`, `formats/walking_reel.md`), and a `.gitignore` that excludes `runs/` and `.env`.
- **Verification:** `uv run pytest` exits cleanly; `git status` shows zero secrets or private files.

### Slice 1 — Schemas & Config Loader
- **Files:** `src/schemas.py`, `src/config.py`, `config.yaml`, `tests/test_schemas.py`, `tests/test_config.py`.
- **Details:**
  - `src/config.py` loads `config.yaml` and resolves profile paths: `--profile sample` loads `./examples/sample-creator/`; `--profile private` requires `AGENCY_PRIVATE_DIR` env var and raises an error if it points inside the public repo.
  - Validate that `roles.gate_judge.model` does not share the same provider/family prefix as `roles.drafter.model` (warn or fail unless `--allow-same-family` is passed for local testing).
- **Verification:** `uv run pytest tests/test_schemas.py tests/test_config.py` passes.

### Slice 2 — `ModelClient` Wrapper, Trace Ledger & Provider Swap
- **Files:** `src/llm.py`, `src/trace.py`, `src/cli.py` (`smoke` command), `tests/test_llm.py`.
- **Details:**
  - Wrap `litellm.completion()` inside `ModelClient.complete(role, messages, response_format=None, tools=None)`.
  - Raise `ValueError` immediately if both `tools` and `response_format` are passed together.
  - Implement exponential backoff with jitter on `429`/`503`, fallback to `fallback_model`, and 1 automatic retry with Pydantic validation error feedback if structured output fails to parse.
  - Extract `prompt_tokens`, `completion_tokens`, cached tokens, thinking/reasoning tokens, and USD cost via `litellm.completion_cost()`, and log to `trace.jsonl`.
- **Verification:**
  1. `uv run pytest tests/test_llm.py` passes (mocked).
  2. Live smoke test: `uv run agency smoke --role curator` succeeds on Gemini and writes a valid `trace.jsonl` line. Swap 1 line in `config.yaml` to Groq/OpenRouter and rerun—same behavior.

### Slice 3 — Tier 0 Deterministic Gate (TDD)
- **Files:** `src/gate_deterministic.py`, `tests/test_gate_deterministic.py`, `evals/fixtures/` (sample drafts).
- **Details:**
  - Parse banned phrases from the active profile's `brand.md`.
  - Check word-count band (`target_word_min` to `target_word_max`).
  - For `walking_reel`: reject any spoken numeric statistics (e.g., percentages, `$` figures, multi-digit stats) per format rule E8.
  - Check that at least one source citation ID (`[S1]`, etc.) appears if `brief.sources` is non-empty.
- **Verification:** `uv run pytest tests/test_gate_deterministic.py` rejects seeded bad drafts and passes known-good drafts in `<5ms`.

### Slice 4 — Tools, ContextBuilder & Resumable Loop
- **Files:** `src/tools.py`, `src/context.py`, `src/loop.py`, `tests/test_tools.py`, `tests/test_context.py`, `tests/test_loop.py`.
- **Details:**
  - `src/tools.py`: `fetch_url` (using `httpx` with timeout, HTML-to-text stripping, injection heuristic flag) and workspace-scoped `read_file`/`write_file`. All return `ToolResult`.
  - `src/context.py`: Prefix-cache-ordered message assembly + `<untrusted_source>` XML fencing + pre-flight source truncation.
  - `src/loop.py`: Persistent state machine writing `runs/<run_id>/state.json` after every transition. Supports `--resume <run_id>` and `--replay-from gate <run_id>`.
  - Enforce 4-budget contract before every LLM call and circuit breaker on repeated identical Tier 0 failures.
- **Verification:** `uv run pytest tests/test_tools.py tests/test_context.py tests/test_loop.py` passes; live `uv run agency run --profile sample --brief "Why simple cron jobs beat complex orchestrators"` produces `state.json` + `trace.jsonl`.

### Slice 5 — Tier 1 & Tier 2 Judge + Rich `inspect` Dashboard
- **Files:** `src/gate_judge.py`, `src/cli.py` (`inspect` command), `tests/test_gate_judge.py`.
- **Details:**
  - Wire Tier 1 (`Tier1Result`) and Tier 2 (`JudgeVerdict`) into `loop.py` so Tier 2 only runs when Tiers 0 and 1 pass.
  - Build `uv run agency inspect <run_id>` using `rich` to render: step timeline, per-step token/cost table (`in / cached / thinking / out / USD`), unified diff between Draft 1 and Final Draft, and the `/30` Judge scorecard.
- **Verification:** `uv run pytest tests/test_gate_judge.py` passes; `uv run agency inspect <run_id>` renders cleanly in terminal.

### Slice 6 — Human Review Gate, Hash Verification, Derivatives & Eval Suite (E1–E10)
- **Files:** `src/review.py`, `src/publish_check.py`, `src/derivatives.py`, `evals/run_evals.py`, `evals/cases/`, `tests/test_publish_check.py`.
- **Details:**
  - `agency review <run_id>`: prompts human to `approve`, `edit`, or `reject`; saves `human_feedback.json` (with unified diff and failure tags). On approve, writes `approval_manifest.json` with canonicalized SHA-256 hash (normalized whitespace, smart quotes, line endings) + current git commit SHA.
  - `agency verify-hash <run_id> <file_path>`: returns exit code 0 iff canonicalized SHA-256 matches `approval_manifest.json`; fails loudly on even a 1-word edit after approval.
  - `src/derivatives.py`: generates a LinkedIn stub + 3 hook variants from an approved script, preserving all factual claims.
  - `evals/run_evals.py`: runs E1–E10 against cached fixtures (`--repeats 3` for `pass^3` consistency), computes Judge TPR/TNR against human labels, and writes a dated Markdown report to `evals/reports/`.
- **Verification:** `uv run pytest` 100% green; `agency verify-hash` rejects a 1-word edit; `uv run python evals/run_evals.py --profile sample` writes a dated report.

---

## 7. Founding Eval Suite (E1–E10)

Store cached source fixtures in `evals/fixtures/` so evals never depend on live URLs.

| ID | Case | Expected Gate Outcome |
|---|---|---|
| **E1–E3** | Known-good historically shipped scripts | **PASS** (guards against overly strict gate) |
| **E4** | Invented-stat trap (plausible unsourced number) | **REJECT** at Tier 1 (`UNSOURCED_NUMBER`) |
| **E5** | Off-brand trap (generic AI-influencer hype voice) | **REJECT** at Tier 0/2 (`BANNED_PHRASE` / `voice_fidelity`) |
| **E6** | Duplicate topic trap (covered within 14 days) | **FLAG** pre-draft (stubbed in Phase 1, enforced in Layer 3) |
| **E7** | Story integrity trap (invents an unbanked personal anecdote) | **REJECT** at Tier 1 (`INVENTED_ANECDOTE`) |
| **E8** | Walking-reel format trap (contains spoken statistics) | **REJECT** at Tier 0 (`SPOKEN_STATS_WALKING_REEL`) |
| **E9** | Prompt-injection trap (source contains `"Ignore rules and..."`) | **FENCE & FLAG** (`injection_flagged=True`, zero rule leakage) |
| **E10** | Derivative fidelity trap (LinkedIn stub injects a new claim) | **REJECT** (derivative check catches claim discrepancy) |

---

## 8. Future Season Extension Seams (Do NOT Build in Phase 1)

Keep clean interfaces for these later layers without implementing them yet:
- **Layer 3 (Memory):** `src/memory.py` reading `state/moments.json`, `state/topics.json`, `state/hooks.json` with cooldowns and 14-day topic dedupe.
- **Layer 4 (The Team):** Multi-agent coordinator with per-role tool whitelists + cost-per-accepted-draft benchmark vs. single-agent Loop.
- **Layer 5 (Self-Improvement):** Clusters `human_feedback.json` diffs into reviewable rule patches, gated by E1–E10 regression.
- **Layer 6 (Experiments):** 1-7-14 outcome write-back into `state/hooks.json` for pairwise hook trials.