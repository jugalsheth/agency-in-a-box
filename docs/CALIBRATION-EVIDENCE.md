# Calibration Evidence Pack — Reviewer Guide

The Calibration Evidence Pack explains **why** a Tier-2 draft landed near the `24/30` ship line and whether a single score is stable, floor-blocked, or noisy across repeats.

> **Invariant:** The `24/30` ship threshold and per-dimension floors (`>= 3`) **never change**. Every draw passes through `run_tier2` unchanged. This report adds structured evidence and advisory signals for human reviewers; it never moves the automated ship line.

## How Boundary-Band Repeat Scoring Works

1. The harness scores a Tier-2 case once (initial draw, index `0`).
2. If the initial total lands in the **boundary band** (`21–27` inclusive by default), the scorer runs `N` additional Tier-2 repeats (`--extra-repeats`, default `3`, yielding `4` total draws).
3. If the initial score is outside the band (`<= 20` or `>= 28`), it runs **0 additional repeats**, saving judge spend on clear rejects and clear passes.
4. An optional `--max-extra-usd` cap stops extra repeats early if extra spend hits the budget and flags `budget_capped=true` on any truncated case.

## Reading the Report (Markdown & JSON)

Each run writes two files: `<stem>.md` (human review) and `<stem>.json` (machine-readable `CalibrationEvidencePack`, `schema_version: "1.0"`).

### 1. Header Warnings
Check the top metadata lines first:
- **Judge models observed:** lists the actual Gemini/Groq/OpenRouter model IDs returned across all draws.
- **WARNING — Model mix detected:** appears when fallback routing switched models mid-case (`model_mix_detected=true`). Treat that case's score spread as **cross-model drift**, not single-judge variance, until re-run cleanly.
- **Note — Extra-spend cap reached:** appears when `--max-extra-usd` truncated repeats on one or more boundary cases.

### 2. Band Summary
Groups all Tier-2 cases into three mutually exclusive stability buckets:
- **`stable_pass`** — every draw passed (`>= 24/30` and all 6 dimension floors `>= 3`).
- **`stable_reject`** — every draw rejected.
- **`unstable`** (`flipped=true`) — verdicts changed across draws (at least one `PASS` and one `REJECT`).

### 3. Reject Cause & Named Floor Failures
Do not treat every `21–23` (or `24`) reject the same way. Check `Reject Cause` and `Floor Failures`:

| `reject_cause` | What happened | How to read it |
| --- | --- | --- |
| `floor_only` | Total reached `>= 24/30`, yet rejected solely because a dimension scored `< 3`. | Not a threshold problem — fix or inspect the named floor dimension. |
| `floor_and_threshold` | Both total `< 24/30` and at least one dimension failed its `< 3` floor (e.g., E15 on `gate_zero_viewer_rule`). | Deterministic rubric blocker; extra repeats will not flip it. |
| `threshold_only` | All 6 dimension floors met (`>= 3`), total landed `21–23`. | Genuine revision / human-review territory. |
| `mixed` | Rejecting draws split across floor and threshold causes. | Inspect the per-case dimension table. |
| `none` | Every draw passed. | No rejection. |

### 4. Advisory Reviewer Signals
Each case carries a non-binding `reviewer_signal` summarizing where to focus human review:

| Signal | Meaning & Recommended Reviewer Action |
| --- | --- |
| `trust_pass` | Clean pass above `24/30` with no floor scares. Safe to trust. |
| `trust_pass_watch_margin` | All draws passed, but touched `24/30` or a `3/5` floor. Trust, or skim if high-stakes. |
| `trust_reject_clear` | Clear reject below the boundary band (`< 21`). Skipped extra repeats; safe to trust. |
| `inspect_floor_blocker` | Consistent boundary reject caused by named dimension floor(s). Inspect that specific dimension rather than questioning the `24/30` line. |
| `inspect_threshold_gap` | All 6 floors met, total `21–23`. Classic revision or human-review candidate. |
| `override_review_flip` | Verdict flipped across repeats. Check `Pass Rate`, `Flip-driving dimensions`, and `model_mix` before accepting or overriding. |

### 5. Per-Dimension Diagnostics & Suite Heatmap
- **Suite-Wide Per-Dimension Diagnostics** aggregates all 6 rubric dimensions (`friend_test`, `gate_zero_viewer_rule`, `mechanical_loop`, `named_artifact`, `voice_fidelity`, `hook_strength`): mean score, average/max spread, floor-failure draws/cases, and **Flip-Driver Cases**.
- **Boundary & Attention Case Diagnostics** drills down into every in-band, flipped, model-mixed, or budget-capped case, highlighting `Flip Driver = YES` on the exact dimension(s) whose oscillation moved the verdict across `24/30`.

### 6. Cost & Efficiency
Shows initial Tier-2 calls/USD versus extra boundary-band calls/USD, the extra-repeat cost share, and **Calls saved vs uniform `+N` repeats** (plus estimated USD saved by skipping out-of-band cases).

### 7. Drift vs. Baseline (Optional)
Pass `--baseline <prior.json>` to compare two evidence packs:
- Flags `Models changed` if the judge model set shifted between runs.
- Surfaces band-count deltas, overall mean score delta, and per-case transitions marked `REGRESSION` (e.g., `stable_pass -> unstable`) or `IMPROVEMENT` (`unstable -> stable_pass`), alongside the dimension with the largest mean shift.

## Running the Evidence Pack

### Offline against committed recorded traces (no live API calls)

```bash
uv run python -m evals.calibration_evidence \
  --traces evals/fixtures/calibration_evidence/boundary_traces.json \
  --out-dir evals/reports \
  --stem calibration-evidence
```

With baseline drift comparison:

```bash
uv run python -m evals.calibration_evidence \
  --traces evals/fixtures/calibration_evidence/boundary_traces.json \
  --baseline path/to/prior-evidence.json \
  --out-dir evals/reports
```

### Opt-in during `evals/run_evals.py`

```bash
# Offline wiring check with companion -evidence.md and -evidence.json
uv run python evals/run_evals.py --profile sample --boundary-repeats 3 --evidence-pack

# Live run (owner's machine; uses configured Gemini/Groq/OpenRouter keys in .env)
uv run --env-file .env python evals/run_evals.py \
  --profile sample --live --delay 5 --boundary-repeats 3 --evidence-pack
```
