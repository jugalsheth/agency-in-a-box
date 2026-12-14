# Agency-in-a-box

[![CI](https://github.com/jugalsheth/agency-in-a-box/actions/workflows/ci.yml/badge.svg)](https://github.com/jugalsheth/agency-in-a-box/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release](https://img.shields.io/badge/release-v0.3.0-blue.svg)](https://github.com/jugalsheth/agency-in-a-box/releases/tag/v0.3.0)
[![tests](https://img.shields.io/badge/tests-305-brightgreen.svg)](https://github.com/jugalsheth/agency-in-a-box/tree/main/tests)

**One idea in → a gated multi-surface ContentPack out** (reel script + LinkedIn post + carousel + newsletter + talking-head), researched, on-voice, cost-traced — then **you** publish by hand.

Local harness (CLI + optional Studio). MIT. Not a chatbot, not an auto-poster.

> **Security:** The API has **no auth** — localhost only. See [SECURITY.md](SECURITY.md). Approve ≠ social publishing.

![Agency-in-a-box demo — one idea becomes a gated content pack](docs/demo.gif)

The $0 demo — no API keys and no clone.

## Zero-clone demo ($0, no API keys)

```bash
uvx --from git+https://github.com/jugalsheth/agency-in-a-box agency demo
```

That installs the package directly from GitHub into uv's isolated tool
environment — no PyPI package, clone, or API keys. It writes the demo under
`./runs/run_demo/` in your current directory. You should see
`DEMO — recorded responses, $0 spent`, status `PASSED_GATE`, pack `complete`,
`budget_usd=0.00`, and an export zip under `runs/run_demo/export/`.

From a clone, the same demo is:

```bash
uv sync
uv run agency demo
```

Studio is clone-only (the wheel does not bundle the Next.js app). After the
one-time `cd web && npm ci`, run `uv run agency studio`, then open Quick setup
→ **Try the demo ($0)**.

```text
# Exported demo pack (tree)
pack_run_demo.zip
├── pack.json
├── reel_script.md / .txt
├── linkedin_post.txt
├── newsletter_item.md
├── hooks.md / checklist.md / cover.md / shot_list.md / caption.txt
├── linkedin_cover.png
└── carousel/
    ├── slides.md
    └── slide-01.png … slide-08.png
```

## Screenshots

Studio pack view (desktop):

![Studio pack surfaces](docs/phase2-e-desktop.png)

Mobile (390px):

![Studio mobile](docs/phase2-e-mobile-390.png)

## AI content creation harness

| Surface | Path | Run with |
| --- | --- | --- |
| Core harness + `agency` CLI | `src/` | Python 3.12+ / `uv sync` |
| Local API + Studio (clone-only) | `api/` + `web/` | Node 22+: `cd web && npm ci` once, then `uv run agency studio` |
| Sample creator | `examples/sample-creator/` | Works with no private dir |
| Zero-key demo fixtures | `examples/demo/` | `agency demo` / `POST /demo` |

- **Minimum path:** the `uvx` command above — no clone or keys.
- **Live path:** add keys to `.env`, then `agency run` or Studio compose.
- **Private brands:** `$AGENCY_PRIVATE_DIR/profiles/<slug>/` outside this repo.

## Cost (honest)

| Route | Cost | Notes |
| --- | --- | --- |
| `agency demo` | **$0.00** | Recorded replay; measured 2026-12-06 via `tests/test_demo.py` |
| Live standard pack | capped at **$0.25**/run | `config.yaml` → `budgets.max_usd_per_run`; design target ≤ ~$0.05/pack depending on models/pricing |
| Premium judge | higher | Extra Tier-2 call only on borderline scores when `quality=premium` |

Live USD varies with provider pricing and round count; every call is in `runs/<id>/trace.jsonl`.

## Works with Gemini, Groq, and OpenRouter models

```bash
uv sync
cp .env.example .env   # GEMINI_API_KEY + GROQ_API_KEY or OPENROUTER_API_KEY

uv run pytest
cd web && npm ci && cd ..   # one-time Studio dependencies
uv run agency studio        # API + Studio → http://localhost:3000; Ctrl-C stops both

# Private profile from 3–5 of your past posts:
uv run agency profile init \
  --slug my-brand --display-name "My Brand" \
  --persona "Calm practical coach" --audience "Busy walkers" \
  --from-exemplars ./path/to/my-posts/
```

Studio Quick setup can paste the same posts (separate with a `---` line) or run the $0 demo.

Model IDs live only in `config.yaml` (LiteLLM routing in `src/llm.py`). Swap Gemini ↔ Groq ↔ OpenRouter by editing that file — not application code.

## Why this exists

Solo creators need a **production line**, not another chat thread:

1. **Rules and memory as files you own** — brand, gatekeeper, exemplars, moments, topics on disk.
2. **Bounded loop** — hard caps on rounds, tokens, wall-clock, and USD.
3. **Human is the publish boundary** — approve writes a SHA-256 manifest; `verify-hash` fails on a one-word edit. Never posts to social APIs.
4. **Provider-agnostic** — LiteLLM only in `src/llm.py`; model IDs only in `config.yaml`.
5. **Multi-surface pack** — one gated idea → reel + LinkedIn + carousel + newsletter (+ talking head), claim-checked.

## How the eval gate works

Drafts face a three-tier gate before a human ever sees them: deterministic Tier 0, narrow grounding/leak Tier 1 checks, then a cross-family Tier 2 judge with a **24/30** ship threshold and dimension floors.

The [2026-12-14 live calibration report](evals/reports/2026-12-14-3.md) ran E1–E32 three times with Gemini 3.1 Flash-Lite at Tier 1 and Groq gpt-oss-120b at Tier 2: **pass^3 0.906 (29/32 consistent matches)**, overall TPR **1.000**, TNR **0.708**, Tier-2 TPR **1.000**, Tier-2 TNR **0.708**, total **$0.090764**. Human-pass Tier-2 scores were 21–27 and human-reject scores 11–20, but 7 of 24 good draws fell below 24. That is a small synthetic suite with authored rejects, not proof of general calibration, so the threshold stays at 24/30 while real dogfooding labels are collected. See [evals/README.md](evals/README.md). Approving still does not publish — you do.

## Why not just ChatGPT?

For a one-off draft, brainstorm, or quick rewrite, chat is usually the right tool: faster to open and no setup. This harness is for work that repeats under your name.

| | Chat | Agency-in-a-box |
| --- | --- | --- |
| Memory | Thread context can drift or disappear | Run state plus voice rules, moments, cooldowns, and topic history as files you own |
| Sources | Depends on the product and thread | Fetched/cached pages or pasted text; invented source IDs fail deterministically |
| Quality | You review, or a model reviews itself | Deterministic checks, grounding checks, then a cross-family judge at 24/30 with floors |
| Evidence | Usually no project eval set | 32 published cases and live reports, including misses and limitations |
| Cost | Often invisible per workflow | Hard $0.25 default run cap, per-call trace, recorded $0.00 demo |
| Approval | A copied version can drift | SHA-256 manifest; edit after approval and `verify-hash` fails |
| Output | One answer at a time | One claim-checked idea across reel, LinkedIn, carousel, newsletter, and talking head |

Use chat when nothing depends on repeating it. Use the harness when rules, sources, budgets, and provenance need to survive the thread.

## What this is not

- **Not a publisher** — no Meta, LinkedIn, X, Buffer, or Postiz APIs. Export + manual post.
- **Not a video editor** — shot lists and cover/carousel **text templates** only; no TTS, no image generation APIs.
- **Not hosted SaaS** — localhost single-user; you run the process.
- **Not a multi-agent swarm** — one `AgencyLoop`, no LangGraph/CrewAI.

## Architecture & contributing

- Current map: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [Roadmap — vote with a 👍](docs/ROADMAP.md)
- [Discussions](https://github.com/jugalsheth/agency-in-a-box/discussions)
- Phase 1 history / invariants source: [BUILD.md](BUILD.md)
- Studio notes: [web/README.md](web/README.md)
- Contribute: [CONTRIBUTING.md](CONTRIBUTING.md)
- Security: [SECURITY.md](SECURITY.md)
- Code of Conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
