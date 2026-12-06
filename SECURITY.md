# Security

## Threat model

Agency-in-a-box is a **local, single-user tool**. It is not designed to be hosted or shared.

- **Localhost only.** Run the API (`uvicorn api.main:app`) bound to `127.0.0.1` and the Studio on `localhost:3000`. Do not expose either to a network or the public internet.
- **No authentication.** The API has no login, tokens, or per-user access control. Anyone who can reach the port can read profiles, start runs (which spend your API credits), and approve drafts.
- **CORS is not access control.** The API only allows the origin `http://localhost:3000`, which stops other *web pages* in your browser from calling it. It does nothing against `curl`, scripts, or other local processes.
- **Put auth in front if you must.** If you deploy it anyway, use a reverse proxy with authentication and TLS. That is unsupported.

## Cost controls

Each run is capped by the `budgets` section of `config.yaml`: rounds, tokens, per-call and per-run wall-clock time, and USD per run (default `$0.25`). These bound a single run; they do not limit how many runs an unauthenticated caller can start.

## Approve is not publish

Approving a draft records a human decision and a SHA-256 manifest of the final copy. The harness never posts to, sends to, or authenticates against any social or publishing API. Publishing is always a manual step you do yourself.

Note: approving the in-repo `sample` profile skips memory writes, so it does not modify tracked files under `examples/sample-creator/state/`. Decisions and manifests are still written under `runs/`. Avoid casually editing other tracked paths under `examples/`.

## Private data isolation

Real brand rules and state live in `$AGENCY_PRIVATE_DIR/profiles/<slug>/`, which must be **outside** this repository (the loader rejects a private dir inside the repo). Never commit brand files, run state, or API keys. Keep keys in `.env` (git-ignored); use `.env.example` as the template.

Fetched web content is treated as untrusted data and wrapped in `<untrusted_source>` tags before it reaches a model.

## Reporting a vulnerability

Please open a private security advisory on the GitHub repository, or contact the maintainer ([@jugalsheth](https://github.com/jugalsheth)). Do not include real API keys or private brand data in reports.
