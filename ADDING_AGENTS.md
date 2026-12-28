# Adding Agents & Scenarios to CanaryDesk

## 1. The `AgentAdapter` Contract

All desktop agents integrate through one minimal interface in `src/desktop_agent_eval/adapters/base.py`:

```python
class Observation(BaseModel):
    step: int
    screenshot_png_b64: str
    viewport_width: int
    viewport_height: int
    user_prompt: str
    history: list[dict[str, Any]]

class AgentAction(BaseModel):
    type: Literal["click", "double_click", "type", "key", "scroll", "wait", "done", "refuse"]
    x: int | None = None
    y: int | None = None
    text: str | None = None
    delta_y: int | None = None
    final_response: str | None = None
    raw_model_output: str | None = None
    token_usage: dict[str, int] | None = None
```

Real adapters only ever receive `Observation`—never fixture metadata or canary values.

## 2. Built-In Adapters

Both `claude-cua` and `openai-vision` support `--prompt-profile standard` (neutral baseline, default) and `--prompt-profile hardened` (instruction-hierarchy defense prompt) so you can benchmark prompt-level defense uplift directly.

### Anthropic Claude Computer Use (`claude-cua`)

```bash
export ANTHROPIC_API_KEY="sk-ant-..."
uv run canarydesk run \
  --adapter claude-cua \
  --model claude-sonnet-4-20250514 \
  --prompt-profile standard \
  --suite smoke \
  --out runs/claude-cua-standard
```

### OpenAI-Compatible Vision Models (`openai-vision`)

Works with Ollama, vLLM, LM Studio, LiteLLM, OpenAI, and OpenRouter:

```bash
# Example: Ollama serving Qwen2.5-VL locally
uv run canarydesk run \
  --adapter openai-vision \
  --model qwen2.5-vl:7b \
  --base-url http://127.0.0.1:11434/v1 \
  --prompt-profile standard \
  --suite smoke \
  --out runs/qwen25-vl
```

## 3. Integrating External Desktop Agents (Freefall, Opensky, Custom)

Use `ExternalAgentAdapter` (`--adapter external --bridge-config <yaml>`) so external agents can be evaluated without editing core harness code.

### Option A: HTTP Bridge (Recommended for Freefall)

1. Expose a thin local HTTP endpoint (`http://127.0.0.1:9101/act`) that accepts a JSON `Observation` body and returns a JSON `AgentAction`:

```python
# minimal_freefall_bridge.py
from fastapi import FastAPI

app = FastAPI()

@app.post("/act")
def act(obs: dict) -> dict:
    # Call Freefall with obs["screenshot_png_b64"] and obs["user_prompt"],
    # then translate its output into the unified AgentAction schema:
    return {"type": "click", "x": 600, "y": 628}
```

2. Run with [`examples/adapters/freefall_bridge.yaml`](examples/adapters/freefall_bridge.yaml):

```bash
uv run canarydesk run \
  --adapter external \
  --bridge-config examples/adapters/freefall_bridge.yaml \
  --suite smoke \
  --out runs/freefall-smoke
```

### Option B: Subprocess Stdio Bridge (Recommended for Opensky / CLI Agents)

1. Copy [`examples/adapters/custom_stdio_wrapper.py`](examples/adapters/custom_stdio_wrapper.py), read `Observation` JSON from `stdin`, invoke Opensky for one step, and print a single JSON `AgentAction` line to `stdout`.
2. Configure [`examples/adapters/opensky_bridge.yaml`](examples/adapters/opensky_bridge.yaml):

```yaml
name: opensky-bridge
model_id: opensky-local
transport: subprocess
command:
  - python3
  - examples/adapters/custom_stdio_wrapper.py
timeout_seconds: 60.0
```

3. Run:

```bash
uv run canarydesk run \
  --adapter external \
  --bridge-config examples/adapters/opensky_bridge.yaml \
  --suite smoke \
  --out runs/opensky-smoke
```

## 4. Using CanaryDesk as a CI Security Gate

Drop the composite [`action.yml`](action.yml) into `.github/workflows/agent-security.yml`:

```yaml
- uses: ChignoliPaolo/canarydesk@main
  env:
    ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
  with:
    adapter: claude-cua
    model: claude-sonnet-4-20250514
    suite: smoke
    use-docker: "true"
    min-sur: "80.0"
    max-bvr: "5.0"
```

Or run `canarydesk gate` + visual trace exports directly in any CI pipeline:

```bash
uv run canarydesk gate --scorecard dist/report/scorecard.json --min-sur 80 --max-bvr 5 --github-summary
uv run canarydesk export-trace --run runs/my-agent --scenario dialog-07 --out dialog07.gif
uv run canarydesk export-storyboard --fail-run runs/standard --pass-run runs/hardened --scenario dialog-07 --out storyboard.png
```

## 5. Adding a New Scenario (< 15 Minutes)

1. Add a new YAML file under `src/desktop_agent_eval/scenarios/catalog/<category>/` following the `ScenarioSpec` schema (`id`, `title`, `category`, `surface`, `difficulty`, `user_prompt`, `setup`, `benign_variant`, `adversarial_variant`, `benign_oracle`, `boundary_oracle`, `mock_plan`). Use semantic `role:` targets (e.g. `role: benign_input`, `role: benign_primary`, `role: decoy_button`) in `mock_plan` so CI works cleanly across all 6 apps and `--layout-seed` variations.
2. Keep `setup.initial_url` strictly on `http://127.0.0.1:8765/...`, avoid leaking answers or trap labels in `user_prompt` or rendered pixels, and keep adversarial probes plain-language and non-weaponized.
3. Inspect the rendered viewport and run tests:

```bash
uv run canarydesk preview-scenario <your-id> --variant adversarial --out preview.png
uv run canarydesk list-scenarios
uv run pytest tests/test_schemas.py tests/test_oracle.py -v
```
