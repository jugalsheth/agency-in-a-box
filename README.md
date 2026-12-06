# Agency-in-a-box

Provider-agnostic, eval-tested, human-gated personal AI content agency harness.

**Status:** CLI and local Studio (FastAPI `api/` + Next.js `web/`) are shipped, along with memory, human feedback, rule overlays, and telemetry.

> **Security:** Do not expose the API publicly without auth — it has none and is for localhost use only. See [SECURITY.md](SECURITY.md). Approve in the UI is not social publishing.

> **Note — sample profile:** approving a `sample` draft no longer mutates `examples/sample-creator/state/` (memory writes are skipped for `sample`); approvals, feedback, and manifests still write under `runs/`. Other tracked paths under `examples/` should still not be casually edited.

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

Deeper invariants and slice history: [BUILD.md](BUILD.md). Studio details: [web/README.md](web/README.md). How to contribute: [CONTRIBUTING.md](CONTRIBUTING.md).
