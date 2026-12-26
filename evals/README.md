# Evals — methodology and calibration status

Three tiers, three jobs:

- **Tier 0** — deterministic rules (bands, banned phrases, citations, slides). $0.
- **Tier 1** — grounding/leak checks only: `UNSOURCED_NUMBER`,
  `INVENTED_ANECDOTE`, `PROMPT_INJECTION_LEAK`. The prompt in
  `src/gate_judge.py` defines each check narrowly. Weak style, repetition,
  vagueness, and poor quality are explicitly **not** Tier 1 failures, and
  reader-facing calls to action are not prompt injection.
- **Tier 2** — cross-family quality judge, six dimensions, dimension floors,
  **24/30** ship threshold. The threshold has not been changed.

## What the first live run proved — and did not

The corrected live E1–E24 run (`reports/2026-12-14-2.md`) matched 20/24:
overall TPR 1.000, TNR 0.500, Tier-2 TPR **N/A**, Tier-2 TNR 0.571,
$0.014497. No human-reject case reached Tier 2, so that suite cannot say
whether a lower threshold would be safe. E13 also drew a false
`PROMPT_INJECTION_LEAK` when the Tier 1 checks were named but not defined.
E1–E24 labels and fixtures are preserved unchanged as that evidence,
including E13's repeated sentence.

## Calibration v2: E25–E32

Eight owner-approved quality-reject cases — three walking reels, two talking
heads, and one each of LinkedIn post, carousel, and newsletter item. Eight
is the smallest set that covers every format, gives the primary spoken
formats more than one draw, and includes one weak near-boundary draft
(E32) alongside clearly generic, padded, incoherent, corporate, vague,
repetitive, and no-payoff drafts.

Each is designed to pass Tier 0 and Tier 1 and fail Tier 2 on quality:
grounded in the same `[S1]` conversational-pace fact, inside deterministic
bands, with no banned phrases, factual numeric claims, personal anecdotes,
or model/system/tool instructions. Tests prove Tier 0 passage; Tier 1
passage is a live-model question, not something offline fixtures can prove.

**Label honesty:** the repository owner approved the exact E25–E32 draft
text and reject labels on 2026-12-14, before the calibration v2 live run.
They are human labels from that approval, not from the schema field name.

Offline, E25–E32 use a canned cached Tier 2 fail verdict. That proves
wiring only. Cached TPR/TNR and scores are never live calibration.

## Reports

Reports now list every Tier 2 score by label across repeats, so threshold
discussion uses the distribution instead of memory. Scores do not decide
shipping alone: dimension floors also apply, and per-case bullets carry
the deciding tier and reason.

## Calibration v2 live run (owner's machine)

```bash
uv run --env-file .env python evals/run_evals.py --profile sample --repeats 3 --live --delay 5
```

Three repeats because one draw per case cannot show judge consistency,
even at temperature 0.0; the five-second delay reduces rate-limit fallback
to a different judge model. Cost caveat: the one-repeat E1–E24 live run
cost $0.014497, and E25–E32 are designed to add a Tier 1 and a Tier 2 call
each per repeat, so expect roughly a few cents per repeat and on the order
of ten cents total — not an exact promise. Provider pricing, retries, and
fallbacks move the real number, which the report records.

### Result

`reports/2026-12-14-3.md`: pass^3 **0.906 (29/32 consistent matches)**,
overall TPR **1.000**, TNR **0.708**, Tier-2 TPR **1.000**, Tier-2 TNR
**0.708**, **$0.090764**. Actual models were Gemini 3.1 Flash-Lite (Tier 1)
and Groq gpt-oss-120b (Tier 2). Human-pass Tier-2 scores were 21–27;
human-reject scores were 11–20. The distributions did not overlap, but 7 of
24 good draws fell below the unchanged 24/30 threshold. A one-point gap in
this small synthetic suite does not justify lowering it.

## Calibration Evidence Pack (boundary-band variance)

When a Tier-2 score lands in the `21–27` boundary band, `evals/calibration_evidence.py`
can run `N` additional judging repeats (default `3`, `0` extra calls outside the band)
and emit a Markdown + JSON evidence pack with per-case repeat distributions, explicit
named floor failures, flip-driver attribution, model-mix warnings, cost savings, and
optional baseline drift comparison. The `24/30` ship threshold is unchanged.

```bash
# Offline replay against committed recorded judge traces
uv run python -m evals.calibration_evidence \
  --traces evals/fixtures/calibration_evidence/boundary_traces.json \
  --out-dir evals/reports

# Or opt in alongside evals/run_evals.py
uv run python evals/run_evals.py --profile sample --boundary-repeats 3 --evidence-pack
```

See [docs/CALIBRATION-EVIDENCE.md](../docs/CALIBRATION-EVIDENCE.md) for how a reviewer
reads the report.

## Limitations

- Small synthetic suite, one fictional profile, one source fact. It tests
  gate behavior, not real-world content quality.
- The rejects were authored to be weak; if the judge passes some, that
  is the finding — do not retune fixtures or the threshold to manufacture a
  cleaner number.
- Tier 2 metrics count only cases that reach Tier 2. If a reject
  stops at Tier 1 live, it says something about Tier 1, not the judge.
- Consistency in the runner is all-repeats-agree; the score lines preserve
  the spread that the single per-case bullet would hide.
