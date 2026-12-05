# Agency-in-a-box

Provider-agnostic, eval-tested, human-gated personal AI content agency harness (Phase 1).

## Quickstart

```bash
uv sync
cp .env.example .env   # add API keys; never commit .env
uv run pytest
```

- **Sample profile:** fictional creator under `examples/sample-creator/`
- **Private profile:** set `AGENCY_PRIVATE_DIR` to a directory *outside* this repo
- **Vendor models:** only edit `config.yaml`

See [BUILD.md](BUILD.md) for invariants and the slice build plan.
