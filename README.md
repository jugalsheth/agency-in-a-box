# Agency-in-a-box

Provider-agnostic, eval-tested, human-gated personal AI content agency harness.

**Status:** CLI and local Studio (FastAPI `api/` + Next.js `web/`) are shipped, along with memory, human feedback, rule overlays, and telemetry.

> **Security:** Do not expose the API publicly without auth — it has none and is for localhost use only. See [SECURITY.md](SECURITY.md). Approve in the UI is not social publishing.

> **Note — sample profile:** approving a `sample` draft no longer mutates `examples/sample-creator/state/` (memory writes are skipped for `sample`); approvals, feedback, and manifests still write under `runs/`. Other tracked paths under `examples/` should still not be casually edited.

## The problem

Solo creators and small brands want AI help that stays on-voice, on-brand, and under budget — without:

- **Prompt-chat drift.** A long ChatGPT thread is not a process. Context bloats, voice slips, and you cannot replay or audit what happened.
- **Auto-publish risk.** Most “AI social” tools optimize for posting. One bad draft live is worse than no draft.
- **Vendor lock-in.** Hardcoding OpenAI (or any one stack) into business logic makes model swaps a rewrite, not a config change.
- **Brand leakage.** Mixing real creator rules, moments, and keys into a public template makes open-source and personal use unsafe.
- **Invisible cost.** Token spend without honest USD accounting and caps turns experiments into surprise bills.

Agency-in-a-box is a **local harness**, not another chatbot: brief → sources → draft in *your* voice → gated revision → human approve → hash check before *you* publish.

## Why this exists

Creators need agency-shaped workflow with engineering-grade guardrails:

1. **Rules and memory as files you own** — brand, gatekeeper, exemplars, moments, topics live on disk (sample in-repo; real brands outside the repo).
2. **A bounded loop, not an endless chat** — hard caps on rounds, tokens, wall-clock, and USD, plus a circuit breaker on repeated Tier-0 failures.
3. **Human is the publish boundary** — approve writes feedback + a SHA-256 manifest; `verify-hash` fails on a one-word edit. The harness never posts to social APIs.
4. **Provider-agnostic by construction** — LiteLLM only in `src/llm.py`; model IDs only in `config.yaml` (overlays for per-profile experiments).
5. **Eval- and telemetry-friendly** — offline tests, optional live evals, per-call traces, and cross-run cost/pass summaries.

Optional Studio (`web/`) is the same harness with a manuscript-first UI — not a Retool ops console and not a hosted multi-user product.

## What makes it different

Most AI writing tools are either a chat box, a CMS plugin, or an auto-scheduler. This one is a **gated production line** you run locally:

| Usual pattern | Agency-in-a-box |
| --- | --- |
| One model / one vendor in app code | Swap Gemini ↔ Groq ↔ OpenRouter via `config.yaml` |
| Growing chat history as “memory” | Stateless revision rounds; reassemble context each round |
| Soft style prompts only | Deterministic Tier 0 + LLM Tier 1/2; **cross-family** judge vs drafter |
| Approve = post | Approve = manifest; publish stays manual (`Approve ≠ Authorize`) |
| Brand files in the same repo as the tool | Two-artifact isolation: public sample vs `$AGENCY_PRIVATE_DIR` |
| Cost as an afterthought | Per-call traces, pricing overrides, budget caps, undercount telemetry |
| Hosted black box | MIT monorepo: CLI + API + Studio source you can read and fork |

**Unique in combination:** human-gated publish boundary + hash verification, private-brand isolation, cross-family judging, provider-agnostic config, and honest cost accounting — as one offline-testable harness with an optional Studio.

## What you get

This is a **local monorepo template** (MIT), not a hosted service and not a single `pip install` product. Clones get the whole repo:

| Surface | Path | Run with |
| --- | --- | --- |
| Core harness + `agency` CLI | `src/` | Python 3.12+ / `uv sync` |
| Local API | `api/` | `uv run uvicorn api.main:app --port 8000` |
| Studio UI (optional) | `web/` | Node 22: `cd web && npm ci && npm run dev` → http://localhost:3000 |
| Sample creator | `examples/sample-creator/` | Works with no private dir |

- **Minimum path:** Python/`uv` + the sample profile — CLI-only is enough.
- **Full Studio path:** also Node 22 and two terminals (API + `web/`). Studio ships as source in this repo; it is not an npm package.
- **Your data stays local:** API keys in `.env`; real brands under `$AGENCY_PRIVATE_DIR` outside the repo; run artifacts under gitignored `runs/`. Approve is not social publishing.

## Quickstart (3 steps)

```bash
# 1) Env
uv sync
cp .env.example .env   # add GEMINI_API_KEY + GROQ_API_KEY or OPENROUTER_API_KEY
# Optional private brands (must be outside this repo):
#   export AGENCY_PRIVATE_DIR=/absolute/path/to/private-agency

# 2) Verify + Studio (optional)
uv run pytest
uv run uvicorn api.main:app --reload --port 8000   # terminal A
cd web && npm ci && npm run dev                    # terminal B → http://localhost:3000

# 3) Create a profile (pick one)
# UI: open Studio → Quick Setup → Run sample draft (no private dir needed)
#     or Create private profile (requires AGENCY_PRIVATE_DIR)
# CLI:
uv run agency profile init \
  --slug my-brand --display-name "My Brand" \
  --persona "Calm practical coach" --audience "Busy walkers"
```

- **Sample profile:** in-repo fictional creator under `examples/sample-creator/` — works without `AGENCY_PRIVATE_DIR`
- **Private profiles:** `$AGENCY_PRIVATE_DIR/profiles/<slug>/` only; never commit brand files here
- **Vendor models:** only edit `config.yaml`

Deeper invariants and slice history: [BUILD.md](BUILD.md). Studio details: [web/README.md](web/README.md). How to contribute: [CONTRIBUTING.md](CONTRIBUTING.md). Security model: [SECURITY.md](SECURITY.md).
