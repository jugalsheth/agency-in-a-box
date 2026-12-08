---
name: Bug report
about: Something broke in the harness, CLI, API, or Studio
title: ""
labels: bug
---

## What happened

<!-- What did you see? Paste the error or unexpected output. -->

## Expected

<!-- What should have happened instead? -->

## Repro steps

1. Command run:
   ```bash
   # e.g. uv run agency run --profile sample --brief "..."
   ```
2. `config.yaml` model section (keys **REDACTED** — paste the `roles:` block only, strip any secrets):
   ```yaml
   roles:
     # paste here
   ```
3. OS + Python version:
   - OS:
   - Python (`python --version`):

## Run artifacts

<!-- If you have a run under `runs/<run_id>/`, paste a short `trace.jsonl` / telemetry snippet (no API keys, no private brand text). -->

## Demo check

- [ ] I ran `uv run agency demo` and it **worked**
- [ ] I ran `uv run agency demo` and it **failed the same way**
