# Contributing

Agency-in-a-box is a provider-agnostic, human-gated content harness. Keep changes small, test-driven, and free of private brand data.

## Setup

**Harness (required)**

```bash
uv sync
cp .env.example .env   # add keys locally; never commit .env
uv run pytest
```

**Studio (optional UI)** — Node 22 (see `web/.nvmrc`):

```bash
cd web && npm ci && cd ..   # one time
uv run agency studio        # http://localhost:3000; Ctrl-C stops API + web
```

CORS allows the configured Studio localhost origin only (default `http://localhost:3000`). Do not expose the API without auth.

## TDD

1. Write a failing test under `tests/` (`uv run pytest` must fail for the right reason).
2. Implement the minimal fix.
3. Keep the suite green (`uv run pytest`).

Unit tests must stay **offline**: mock `ModelClient`, use cached fixtures under `evals/fixtures/`. Never hit live LLMs or live URLs in `tests/`.

Live evals (`uv run python evals/run_evals.py --live`) are optional, cost money, and **must not** run in CI.

Studio checks:

```bash
cd web && npm run lint && npm run typecheck
```

## Private data isolation

- Public sample data only: `examples/sample-creator/`.
- Real brands live under `$AGENCY_PRIVATE_DIR/profiles/<slug>/` **outside** this repo.
- Never commit `.env`, `runs/`, private profiles, API keys, or personal brand/rules files.

## Hard product rules

- No social publish / post / auth to external publishing APIs (`Approve ≠ Authorize`).
- `litellm` only in `src/llm.py`; model vendor strings only in `config.yaml`.
- Never mix `tools` and `response_format` in one LLM call.
- Feedback proposals (`agency feedback summary --write-proposals`) write under `$AGENCY_PRIVATE_DIR/feedback-proposals/` only; `agency feedback apply <id> --yes` mutates private brand/gatekeeper with a backup — never sample/`examples/`, never auto-apply.
- Studio role edits write `roles.overlay.yaml` under the active profile dir (gitignored); never mutate shared repo `config.yaml`.
- Cross-run costs/pass rates: `agency telemetry summary` (read-only over `runs/*/state.json` + `trace.jsonl`).
- See [BUILD.md](BUILD.md) for full invariants; [README.md](README.md) is the 3-step front door; Studio notes in [web/README.md](web/README.md).

## Pull requests

- Include tests for behavior changes.
- Confirm the PR does not add private paths, keys, or live-eval CI steps.
- Prefer one focused change per PR.
