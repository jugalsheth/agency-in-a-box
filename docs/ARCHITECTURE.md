# Architecture (current)

Living overview of the shipped harness. Phase 1 history and slice order live in [BUILD.md](../BUILD.md) (historical banner). Product claims that must stay true are audited in [README.md](../README.md).

## What it is

A **local, provider-agnostic content production line**: brief → researched sources → draft in a creator voice → Tier 0/1/2 gates → multi-surface **ContentPack** → human approve + hash verify → **you** publish manually.

Not a chatbot, not a hosted multi-user product, not a social publisher.

## Surfaces

| Surface | Path | Notes |
| --- | --- | --- |
| Core + CLI | `src/`, `agency` | Loop, gates, pack, memory, outcomes, demo |
| Local API | `api/` | FastAPI, localhost only, **no auth** |
| Studio | `web/` | Clone-only Next.js UI; `agency studio` boots it with the API |
| Sample brands | `examples/sample-*` | Fictional; safe to ship |
| Zero-key demo | `examples/demo/` | Recorded replay; wheel force-includes config + fictional samples for `uvx` |
| Private brands | `$AGENCY_PRIVATE_DIR/profiles/<slug>/` | Outside the repo |

## Hard invariants (still enforced)

1. **Two-artifact isolation** — public repo never holds real brand files or keys.
2. **Single vendor boundary** — `litellm` only in `src/llm.py`; model IDs only in `config.yaml`.
3. **Never mix `tools` and `response_format`** in one completion call.
4. **`reasoning_effort`**, never `thinking_budget`.
5. **Strict-mode-safe** Pydantic schemas for structured outputs.
6. **Tools never throw** — `ToolResult` only from `src/tools.py`.
7. **Untrusted sources fenced** in `<untrusted_source>` via `src/context.py`.
8. **Stateless revision rounds** — reassemble context each round; no chat bloat.
9. **4-budget contract + circuit breaker** — rounds, tokens, wall-clock, USD.
10. **Approve ≠ authorize** — no social/publishing APIs; hash manifest before manual post.
11. **Cross-family judge** — Tier 2 model family ≠ drafter family (config).

## Runtime flow

```text
agency run / POST /runs / agency demo
        │
        ▼
   AgencyLoop (src/loop.py)
        │  research (fetch/cache or paste) → curator brief
        │  drafter → Tier0 → Tier1 → Tier2 (+ optional premium)
        │  on PASSED_GATE → pack assembly (src/pack.py)
        ▼
   runs/<run_id>/
        state.json, trace.jsonl, pack/, export/*.zip
        │
        ▼
   human review → approval manifest → verify-hash → manual publish
        │
        ▼
   optional outcomes (metrics CSV / Studio) → hooks telemetry
```

Demo mode swaps only the model client for `ReplayClient` (`src/replay.py`). Loop, gates, pack, render, and export are real. Installed demos read bundled resources and write `./runs/`; clone demos write repo `runs/`.

## Pack formats (core)

`walking_reel`, `talking_head`, `linkedin_post`, `linkedin_carousel`, `newsletter_item` — see `src/formats.py` and profile `formats_enabled`.

## Config & cost

- Budgets and roles: `config.yaml` (+ optional per-profile overlays).
- Per-call cost in `trace.jsonl`; pack `costs` roll up primary + derivative spend.
- Hard cap default: `$0.25` / run. Demo fixtures: **$0.00**.

## Tests & evals

- Offline unit/contract: `tests/`
- Judge evals: `evals/` (E1–E24, plus owner-approved E25–E32 calibration cases; see `evals/README.md`)
- Money test for demo: `tests/test_demo.py` (no API keys, complete pack, `$0.00` trace)
