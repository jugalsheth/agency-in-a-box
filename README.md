# Agency-in-a-box

[![CI](https://github.com/jugalsheth/agency-in-a-box/actions/workflows/ci.yml/badge.svg)](https://github.com/jugalsheth/agency-in-a-box/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release](https://img.shields.io/badge/release-v0.2.0-blue.svg)](https://github.com/jugalsheth/agency-in-a-box/releases/tag/v0.2.0)
[![tests](https://img.shields.io/badge/tests-299-brightgreen.svg)](https://github.com/jugalsheth/agency-in-a-box/tree/main/tests)

**One idea in → a gated multi-surface ContentPack out** (reel script + LinkedIn post + carousel + newsletter + talking-head), researched, on-voice, cost-traced — then **you** publish by hand.

Local harness (CLI + optional Studio). MIT. Not a chatbot, not an auto-poster.

> **Security:** The API has **no auth** — localhost only. See [SECURITY.md](SECURITY.md). Approve ≠ social publishing.

![Agency-in-a-box demo — one idea becomes a gated content pack](docs/demo.gif)

The $0 demo — no API keys. Run it: `uv run agency demo`

## 60-second demo ($0, no API keys)

```bash
uv sync
uv run agency demo
```

You should see `DEMO — recorded responses, $0 spent`, status `PASSED_GATE`, pack `complete`, and an export zip under `runs/run_demo/export/`.

Studio equivalent: start API + `web/`, open Quick setup → **Try the demo ($0)**.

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
| Local API | `api/` | `uv run uvicorn api.main:app --port 8000` |
| Studio UI (optional) | `web/` | Node 22: `cd web && npm ci && npm run dev` |
| Sample creator | `examples/sample-creator/` | Works with no private dir |
| Zero-key demo fixtures | `examples/demo/` | `agency demo` / `POST /demo` |

- **Minimum path:** `uv sync` + `agency demo` — no keys.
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
uv run uvicorn api.main:app --reload --port 8000   # terminal A
cd web && npm ci && npm run dev                    # terminal B → http://localhost:3000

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

Drafts face a three-tier gate before a human ever sees them: deterministic Tier 0, fast Tier 1 checks, then a cross-family Tier 2 judge with a **24/30** ship threshold. Offline evals cover **E1–E24**, plus **E25–E32** owner-approved quality-reject calibration cases (see [evals/README.md](evals/README.md)). Cached offline verdicts prove wiring, not live calibration. Approving still does not publish — you do.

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
