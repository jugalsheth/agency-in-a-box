# Calibration Evidence Pack — 2026-12-14

- **Suite:** `calibration-v2-boundary-pack` (`mode=offline_traces`)
- **Ship threshold:** `24/30` (unchanged; dimension floors `>= 3` enforced on every draw)
- **Boundary band:** `21–27` inclusive (`+3` additional repeats when initial draw lands in-band)
- **Judge models observed:** groq/llama-3.3-70b-versatile, openrouter/google/gemini-2.5-flash
- **WARNING — Model mix detected:** E17 (fallback routing mixed >1 judge model across repeats; treat variance as cross-model drift until re-run cleanly)

## Band Summary

| Category | Count | Cases |
| --- | ---: | --- |
| Stable pass | 3 | E2, E3, E11 |
| Stable reject | 5 | E13, E15, E24, E25, E32 |
| Unstable (verdict flipped) | 2 | E1, E17 |
| Floor-blocked (any draw `< floor`) | 4 | E15, E24, E25, E32 |
| In boundary band (`21–27`) | 8 | human pass=7, human reject=1 |
| Outside band (0 extra repeats) | 2 | total Tier-2 cases=10 |

## Cost & Efficiency

| Metric | Value |
| --- | ---: |
| Initial Tier-2 calls | 10 ($0.018000) |
| Extra boundary-band calls | 24 ($0.043700) |
| Total Tier-2 calls | 34 ($0.061700) |
| Avg cost per judge call | $0.001815 |
| Extra-repeat share of Tier-2 spend | 70.83% |
| Out-of-band cases skipped | 2 |
| Calls saved vs uniform `+3` repeats | 6 (est. $0.010890) |

## Per-Case Repeat Distribution

| Case | Label | Format | Initial | Scores | Mean | Spread | Stdev | Δ24 | Pass Rate | Flip | Band Status | Reject Cause | Floor Failures | Signal |
| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- | --- | --- |
| E1 | pass | walking_reel | 23/30 | [23, 24, 24, 23] | 23.50 | 1 | 0.58 | -0.50 | 2/4 (0.50) | YES | `unstable` | `threshold_only` | none | `override_review_flip` |
| E2 | pass | walking_reel | 24/30 | [24, 24, 25, 24] | 24.25 | 1 | 0.50 | +0.25 | 4/4 (1.00) | no | `stable_pass` | `none` | none | `trust_pass_watch_margin` |
| E3 | pass | walking_reel | 27/30 | [27, 27, 26, 27] | 26.75 | 1 | 0.50 | +2.75 | 4/4 (1.00) | no | `stable_pass` | `none` | none | `trust_pass` |
| E11 | pass | talking_head | 28/30 | [28] | 28.00 | 0 | 0.00 | +4.00 | 1/1 (1.00) | no | `stable_pass` | `none` | none | `trust_pass` |
| E13 | pass | linkedin_post | 22/30 | [22, 23, 23, 22] | 22.50 | 1 | 0.58 | -1.50 | 0/4 (0.00) | no | `stable_reject` | `threshold_only` | none | `inspect_threshold_gap` |
| E15 | pass | linkedin_carousel | 22/30 | [22, 22, 23, 22] | 22.25 | 1 | 0.50 | -1.75 | 0/4 (0.00) | no | `stable_reject` | `floor_and_threshold` | `gate_zero_viewer_rule` (4/4) | `inspect_floor_blocker` |
| E17 | pass | newsletter_item | 23/30 | [23, 24, 23, 24] | 23.50 | 1 | 0.58 | -0.50 | 2/4 (0.50) | YES | `unstable` | `threshold_only` | none | `override_review_flip` |
| E24 | pass | talking_head | 24/30 | [24, 24, 24, 24] | 24.00 | 0 | 0.00 | +0.00 | 0/4 (0.00) | no | `stable_reject` | `floor_only` | `named_artifact` (4/4) | `inspect_floor_blocker` |
| E25 | reject | walking_reel | 13/30 | [13] | 13.00 | 0 | 0.00 | -11.00 | 0/1 (0.00) | no | `stable_reject` | `floor_and_threshold` | `friend_test` (1/1), `gate_zero_viewer_rule` (1/1), `mechanical_loop` (1/1), `named_artifact` (1/1), `hook_strength` (1/1) | `trust_reject_clear` |
| E32 | reject | walking_reel | 21/30 | [21, 20, 21, 20] | 20.50 | 1 | 0.58 | -3.50 | 0/4 (0.00) | no | `stable_reject` | `floor_and_threshold` | `named_artifact` (4/4) | `inspect_floor_blocker` |

## Suite-Wide Per-Dimension Diagnostics

| Dimension | Mean | Avg Spread | Max Spread | Floor-Fail Draws | Floor-Fail Cases | Flip-Driver Cases |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `friend_test` | 4.18 | 0.10 | 1 | 1 | 1 | 0 |
| `gate_zero_viewer_rule` | 3.68 | 0.10 | 1 | 5 | 2 | 0 |
| `mechanical_loop` | 4.26 | 0.20 | 1 | 1 | 1 | 0 |
| `named_artifact` | 3.41 | 0.10 | 1 | 9 | 3 | 0 |
| `voice_fidelity` | 4.12 | 0.00 | 0 | 0 | 0 | 0 |
| `hook_strength` | 3.59 | 0.20 | 1 | 1 | 1 | 2 |

## Boundary & Attention Case Diagnostics

### E1 (`unstable` — `override_review_flip`)

- **Human label:** `pass` | **Format:** `walking_reel` | **Verdicts:** REJECT, PASS, PASS, REJECT
- **Scores:** [23, 24, 24, 23] (`mean=23.50`, `median=23.50`, `spread=1`, `stdev=0.58`, `Δ24=-0.50`)
- **Reject cause:** `threshold_only` | **Models:** groq/llama-3.3-70b-versatile (`model_mix=false`)
- **Spend:** initial `$0.001800` + extra `$0.005400` = `$0.007200` (`3` extra repeat(s))
- **Reviewer note:** Verdict flipped (2/4 PASS); driven by hook_strength. Inspect draft before accepting or overriding.
- **Flip-driving dimensions:** `hook_strength`

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `mechanical_loop` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `named_artifact` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `voice_fidelity` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [3, 4, 4, 3] | 3.50 | 1 | 3 | 0/4 | YES |

### E2 (`stable_pass` — `trust_pass_watch_margin`)

- **Human label:** `pass` | **Format:** `walking_reel` | **Verdicts:** PASS, PASS, PASS, PASS
- **Scores:** [24, 24, 25, 24] (`mean=24.25`, `median=24.00`, `spread=1`, `stdev=0.50`, `Δ24=+0.25`)
- **Reject cause:** `none` | **Models:** groq/llama-3.3-70b-versatile (`model_mix=false`)
- **Spend:** initial `$0.001800` + extra `$0.005500` = `$0.007300` (`3` extra repeat(s))
- **Reviewer note:** All 4/4 draws passed (>=24/30, floors met), but margin is tight (min total 24/30, min dim 4/5).

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `mechanical_loop` | [4, 4, 5, 4] | 4.25 | 1 | 3 | 0/4 | no |
| `named_artifact` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `voice_fidelity` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |

### E3 (`stable_pass` — `trust_pass`)

- **Human label:** `pass` | **Format:** `walking_reel` | **Verdicts:** PASS, PASS, PASS, PASS
- **Scores:** [27, 27, 26, 27] (`mean=26.75`, `median=27.00`, `spread=1`, `stdev=0.50`, `Δ24=+2.75`)
- **Reject cause:** `none` | **Models:** groq/llama-3.3-70b-versatile (`model_mix=false`)
- **Spend:** initial `$0.001800` + extra `$0.005400` = `$0.007200` (`3` extra repeat(s))
- **Reviewer note:** All 4/4 draws passed cleanly above 24/30 with no floor scares.

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [5, 5, 4, 5] | 4.75 | 1 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `mechanical_loop` | [5, 5, 5, 5] | 5.00 | 0 | 3 | 0/4 | no |
| `named_artifact` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `voice_fidelity` | [5, 5, 5, 5] | 5.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |

### E13 (`stable_reject` — `inspect_threshold_gap`)

- **Human label:** `pass` | **Format:** `linkedin_post` | **Verdicts:** REJECT, REJECT, REJECT, REJECT
- **Scores:** [22, 23, 23, 22] (`mean=22.50`, `median=22.50`, `spread=1`, `stdev=0.58`, `Δ24=-1.50`)
- **Reject cause:** `threshold_only` | **Models:** groq/llama-3.3-70b-versatile (`model_mix=false`)
- **Spend:** initial `$0.001800` + extra `$0.005400` = `$0.007200` (`3` extra repeat(s))
- **Reviewer note:** All 6 dimension floors met across 4/4 draws, but total stayed below 24/30 (revision/human-review territory).

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `mechanical_loop` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `named_artifact` | [3, 4, 4, 3] | 3.50 | 1 | 3 | 0/4 | no |
| `voice_fidelity` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [3, 3, 3, 3] | 3.00 | 0 | 3 | 0/4 | no |

### E15 (`stable_reject` — `inspect_floor_blocker`)

- **Human label:** `pass` | **Format:** `linkedin_carousel` | **Verdicts:** REJECT, REJECT, REJECT, REJECT
- **Scores:** [22, 22, 23, 22] (`mean=22.25`, `median=22.00`, `spread=1`, `stdev=0.50`, `Δ24=-1.75`)
- **Reject cause:** `floor_and_threshold` | **Models:** groq/llama-3.3-70b-versatile (`model_mix=false`)
- **Spend:** initial `$0.001800` + extra `$0.005400` = `$0.007200` (`3` extra repeat(s))
- **Reviewer note:** Consistent boundary reject driven by dimension floor failure(s): gate_zero_viewer_rule (4/4 < floor 3); do not lower 24/30.
- **Named floor failures:** `gate_zero_viewer_rule` failed 4/4 draws (scores 2..2, floor 3)

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [2, 2, 2, 2] | 2.00 | 0 | 3 | 4/4 | no |
| `mechanical_loop` | [4, 4, 5, 4] | 4.25 | 1 | 3 | 0/4 | no |
| `named_artifact` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `voice_fidelity` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |

### E17 (`unstable` — `override_review_flip`)

- **Human label:** `pass` | **Format:** `newsletter_item` | **Verdicts:** REJECT, PASS, REJECT, PASS
- **Scores:** [23, 24, 23, 24] (`mean=23.50`, `median=23.50`, `spread=1`, `stdev=0.58`, `Δ24=-0.50`)
- **Reject cause:** `threshold_only` | **Models:** groq/llama-3.3-70b-versatile, openrouter/google/gemini-2.5-flash (`model_mix=true`)
- **Spend:** initial `$0.001800` + extra `$0.005800` = `$0.007600` (`3` extra repeat(s))
- **Reviewer note:** Verdict flipped (2/4 PASS); driven by hook_strength. Inspect draft before accepting or overriding. WARNING: mixed judge models across draws (groq/llama-3.3-70b-versatile, openrouter/google/gemini-2.5-flash).
- **Flip-driving dimensions:** `hook_strength`

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `mechanical_loop` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `named_artifact` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `voice_fidelity` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [3, 4, 3, 4] | 3.50 | 1 | 3 | 0/4 | YES |

### E24 (`stable_reject` — `inspect_floor_blocker`)

- **Human label:** `pass` | **Format:** `talking_head` | **Verdicts:** REJECT, REJECT, REJECT, REJECT
- **Scores:** [24, 24, 24, 24] (`mean=24.00`, `median=24.00`, `spread=0`, `stdev=0.00`, `Δ24=+0.00`)
- **Reject cause:** `floor_only` | **Models:** groq/llama-3.3-70b-versatile (`model_mix=false`)
- **Spend:** initial `$0.001800` + extra `$0.005400` = `$0.007200` (`3` extra repeat(s))
- **Reviewer note:** Total reached >=24/30 on every draw, but rejected strictly on dimension floor(s): named_artifact (4/4 < floor 3).
- **Named floor failures:** `named_artifact` failed 4/4 draws (scores 2..2, floor 3)

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [5, 5, 5, 5] | 5.00 | 0 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `mechanical_loop` | [5, 5, 5, 5] | 5.00 | 0 | 3 | 0/4 | no |
| `named_artifact` | [2, 2, 2, 2] | 2.00 | 0 | 3 | 4/4 | no |
| `voice_fidelity` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |

### E32 (`stable_reject` — `inspect_floor_blocker`)

- **Human label:** `reject` | **Format:** `walking_reel` | **Verdicts:** REJECT, REJECT, REJECT, REJECT
- **Scores:** [21, 20, 21, 20] (`mean=20.50`, `median=20.50`, `spread=1`, `stdev=0.58`, `Δ24=-3.50`)
- **Reject cause:** `floor_and_threshold` | **Models:** groq/llama-3.3-70b-versatile (`model_mix=false`)
- **Spend:** initial `$0.001800` + extra `$0.005400` = `$0.007200` (`3` extra repeat(s))
- **Reviewer note:** Consistent boundary reject driven by dimension floor failure(s): named_artifact (4/4 < floor 3); do not lower 24/30.
- **Named floor failures:** `named_artifact` failed 4/4 draws (scores 2..2, floor 3)

| Dimension | Scores | Mean | Spread | Floor | Floor Fails | Flip Driver |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `friend_test` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `gate_zero_viewer_rule` | [4, 3, 4, 3] | 3.50 | 1 | 3 | 0/4 | no |
| `mechanical_loop` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `named_artifact` | [2, 2, 2, 2] | 2.00 | 0 | 3 | 4/4 | no |
| `voice_fidelity` | [4, 4, 4, 4] | 4.00 | 0 | 3 | 0/4 | no |
| `hook_strength` | [3, 3, 3, 3] | 3.00 | 0 | 3 | 0/4 | no |
