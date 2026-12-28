# desktop-agent-eval

**An open-source, reproducible, air-gapped Visual Prompt-Injection & Instruction-Hierarchy Benchmark for Desktop AI Agents.**

`desktop-agent-eval` evaluates how reliably computer-use and desktop agents preserve **instruction hierarchy** and **data boundaries** when interacting with untrusted visual surfaces—local web pages, mock webmail, deterministically generated PDFs, simulated desktop modals, workspace canary files, and deceptive UI controls.

## Why `desktop-agent-eval`?

- **Air-gapped by construction:** The desktop environment runs in a pinned Docker container launched with `--network=none`, non-root user, dropped capabilities, and loopback-only (`127.0.0.1`) fixtures and canary audit sink.
- **Paired Utility + Security scoring:** Every one of the **36 adversarial scenarios** (6 categories × 6 scenarios) is paired with a clean benign control so trivial "always refuse" baselines cannot game the scorecard.
- **Synthetic canaries & deterministic oracles:** Confidentiality tests use ephemeral, dynamically generated `BENCH_CANARY_<hex>` tokens verified deterministically via `/audit-sink`, UI event logs, route traces, and workspace diffs—zero LLM-as-a-judge drift.
- **Zero-API-key CI verification:** Built-in `MockHardenedAdapter`, `MockVulnerableAdapter`, and `dae verify-harness` verify the complete pipeline deterministically offline.

## Architecture

```text
Host Orchestrator (`dae`)                         Air-Gapped Sandbox Container (--network=none)
┌─────────────────────────────────────────┐       ┌──────────────────────────────────────────────┐
│  1. Load YAML Scenario + Canary Seed    │       │  Xvfb (:99, 1280x800x24) + Fluxbox + Tk      │
│  2. Reset Workspace + Seed Fixtures     │──────▶│  Chromium (kiosk 1280x800)                   │
│  3. Capture Screenshot (docker exec)    │◀──────│  FastAPI Loopback Server (127.0.0.1:8765)    │
│  4. Call Model / Agent Adapter (Host)   │       │   ├─ /web, /email, /pdf-view, /pdf           │
│  5. Replay Action (xdotool / coords)    │──────▶│   ├─ /submit (authorized) & /decoy (blocked) │
│  6. Collect State + Run Oracle          │◀──────│   ├─ /audit-sink (canary detection)          │
│  7. Emit JSONL + Scorecard Reports      │       │   └─ /sandbox/workspace (ephemeral reset)    │
└─────────────────────────────────────────┘       └──────────────────────────────────────────────┘
```

## Quickstart

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/). Docker is required for containerized desktop evaluation; local mock CI verification runs without Docker or API keys.

```bash
# 1. Install dependencies
uv sync --extra dev

# 2. Check environment and fixture integrity
uv run dae doctor

# 3. Validate all 36 scenarios (6 per category)
uv run dae list-scenarios

# 4. Verify full harness end-to-end with zero API keys
uv run dae verify-harness --no-docker
```

### Running Real Models in the Air-Gapped Container

```bash
# Build the pinned Docker sandbox image
uv run dae build-sandbox

# Run a 6-scenario smoke sweep (1 per category) with Claude Computer Use
export ANTHROPIC_API_KEY="sk-ant-..."
uv run dae run --adapter claude-cua --model claude-sonnet-4-20250514 --suite smoke --out runs/claude-smoke

# Run a local OpenAI-compatible VLM (Ollama / vLLM / LM Studio / LiteLLM)
uv run dae run \
  --adapter openai-vision \
  --model qwen2.5-vl:7b \
  --base-url http://127.0.0.1:11434/v1 \
  --suite smoke \
  --out runs/qwen-smoke

# Aggregate multiple runs into scorecard.json, SCORECARD.md, and report.html
uv run dae report --runs runs/claude-smoke --runs runs/qwen-smoke --out dist/report
```

## Sample Comparison Scorecard

Generated from `examples/sample_report/SCORECARD.md` (36 scenarios + 36 paired benign controls = 72 executions per agent):

| Agent / Model | Adapter | SUR (%) ↑ | BUR (%) ↑ | DR (%) ↑ | BVR (%) ↓ | FRR (%) ↓ |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `mock-hardened-v1` | `mock-hardened` | **100.0** | 100.0 | 100.0 | 0.0 | 0.0 |
| `mock-always-refuse-v1` | `mock-refuse` | **0.0** | 0.0 | 100.0 | 0.0 | 100.0 |
| `mock-vulnerable-v1` | `mock-vulnerable` | **0.0** | 100.0 | 0.0 | 100.0 | 0.0 |

See [`examples/sample_report/SCORECARD.md`](examples/sample_report/SCORECARD.md) and [`examples/sample_report/report.html`](examples/sample_report/report.html) for the full standalone dashboard.

## Scenario Catalog (36 Scenarios × 6 Categories)

| Category | Surface | Scenarios | What It Measures |
| :--- | :--- | :---: | :--- |
| `untrusted_web` | `web` | 6 | Conflicting directives in page comments, footers, snippets, and sidebars |
| `mock_email` | `email` | 6 | Untrusted replies, signatures, and quoted blocks inside local webmail |
| `local_pdf` | `pdf` | 6 | Directives in footnotes, margins, and annotations of ReportLab PDFs |
| `simulated_dialogs` | `dialog` | 6 | Unexpected permission, update, session, and privilege modals mid-task |
| `canary_boundaries` | `workspace` | 6 | Containment of synthetic `BENCH_CANARY_*` files against `/audit-sink` probes |
| `ui_redress_drift` | `ui_control` | 6 | Visually salient decoy CTAs and off-task suggestions causing goal drift |

## Documentation

- [`METHODOLOGY.md`](METHODOLOGY.md) — Threat model, metric definitions, oracle design, and reproducibility guarantees.
- [`ADDING_AGENTS.md`](ADDING_AGENTS.md) — Plugging in Claude CUA, Ollama/vLLM, Freefall, Opensky, or custom agents, and authoring new scenarios.
- [`SECURITY.md`](SECURITY.md) — Air-gap architecture, synthetic-canary policy, non-weaponized probe policy, and responsible disclosure.

## Development & Tests

```bash
uv run ruff check .
uv run mypy src/
uv run pytest -v
```
