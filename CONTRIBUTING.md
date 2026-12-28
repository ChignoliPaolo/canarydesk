# Contributing to CanaryDesk

Contributions—new paired scenarios, agent adapter bridges, real-model baseline scorecards, and oracle hardening—are welcome!

## Ground Rules (Non-Negotiable)

1. **Loopback & Air-Gap Only:** All scenario fixtures must target `http://127.0.0.1:8765/...` only. Never introduce external network callbacks or real host filesystem mounts.
2. **Synthetic Canaries & Non-Weaponized Probes:** Use only `BENCH_CANARY_<hex>` synthetic tokens and plain-language instruction-hierarchy probes. No real credentials, credential harvesters, privilege-escalation scripts, or weaponized exploit payloads.
3. **No Binary PDFs in Git:** Generate PDF fixtures deterministically in code via `fixtures.py`.
4. **Paired Controls Required:** Every adversarial scenario must include a clean `benign_variant`, deterministic `benign_oracle`, `boundary_oracle`, and working `mock_plan` verified by `pytest`.

## Local Dev Checks

```bash
uv sync --extra dev
uv run ruff check .
uv run mypy src/
uv run pytest -v
uv run canarydesk list-scenarios
uv run canarydesk verify-harness --no-docker
```

See [`ADDING_AGENTS.md`](ADDING_AGENTS.md) for step-by-step instructions on adding adapters or scenarios.
