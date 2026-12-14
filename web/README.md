# Agency Studio (optional)

Local immersive writing UI over the FastAPI wrapper (`api.main:app`). It does **not** replace the CLI. Studio ships as source in this monorepo (`web/`); it is not published to npm — see [What you get](../README.md#what-you-get) in the root README.

## Requirements

- Node **22** (see `.nvmrc`)
- API running on `http://localhost:8000` (override with `NEXT_PUBLIC_API_URL`)

## Start

From the repo root:

```bash
cd web && npm ci && cd ..   # one time
uv run agency studio
```

Use `--api-port` / `--web-port` if the defaults are busy. The launcher binds
both processes to localhost and stops both on Ctrl-C.

Open [http://localhost:3000](http://localhost:3000).

## First-run setup

On first visit, **Quick Setup** opens (also available from the chrome):

1. **Run sample draft** — uses the in-repo `sample` profile; no `AGENCY_PRIVATE_DIR` required.
2. **Create private profile** (optional) — needs `AGENCY_PRIVATE_DIR` set outside the repo; scaffolds under `profiles/<slug>/`.
3. Put API keys in the repo-root `.env` (never paste keys into the UI).

CLI equivalent: `uv run agency profile init --slug …` (see root [README.md](../README.md)).

## Local-only / OSS notes

- CORS allows the configured Studio localhost origin only (default `http://localhost:3000`). Do not expose the API on a public network without auth.
- This is a single-operator localhost tool, not a multi-user deploy.
- **Approve ≠ Authorize** — Studio review writes feedback/manifest; it does not publish to social platforms.
- Never commit `.env`, `runs/`, `node_modules/`, `.next/`, or private profiles.

## Design

See [DESIGN.md](DESIGN.md) for Studio immersion tokens, journey map, and component IA. Deeper harness docs: [../BUILD.md](../BUILD.md).
