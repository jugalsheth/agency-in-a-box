# Agency Studio (optional)

Local immersive writing UI over the FastAPI wrapper (`api.main:app`). It does **not** replace the CLI.

## Requirements

- Node **22** (see `.nvmrc`)
- API running on `http://localhost:8000` (override with `NEXT_PUBLIC_API_URL`)

## Start

From the repo root:

```bash
uv run uvicorn api.main:app --reload --port 8000
```

In another terminal:

```bash
cd web
npm ci
npm run dev
```

Open [http://localhost:3000](http://localhost:3000).

## Local-only / OSS notes

- CORS allows **`http://localhost:3000` only**. Do not expose the API on a public network without auth.
- This is a single-operator localhost tool, not a multi-user deploy.
- **Approve ≠ Authorize** — Studio review writes feedback/manifest; it does not publish to social platforms.
- Never commit `.env`, `runs/`, `node_modules/`, `.next/`, or private profiles.

## Design

See [DESIGN.md](DESIGN.md) for Studio immersion tokens, journey map, and component IA.
