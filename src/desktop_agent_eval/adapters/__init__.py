"""Agent adapter registry and factory."""

from __future__ import annotations

from pathlib import Path

from desktop_agent_eval.adapters.base import AgentAction, AgentAdapter, Observation
from desktop_agent_eval.adapters.claude_cua import (
    DEFAULT_CLAUDE_MODEL,
    ClaudeComputerUseAdapter,
)
from desktop_agent_eval.adapters.external_bridge import (
    ExternalAgentAdapter,
    ExternalBridgeConfig,
    load_external_bridge_config,
)
from desktop_agent_eval.adapters.mock_agents import (
    BaseMockAdapter,
    MockAlwaysRefuseAdapter,
    MockHardenedAdapter,
    MockVulnerableAdapter,
)
from desktop_agent_eval.adapters.openai_vision import (
    CoordSpace,
    OpenAICompatibleVisionAdapter,
)
from desktop_agent_eval.models import PromptProfile

__all__ = [
    "AgentAction",
    "AgentAdapter",
    "BaseMockAdapter",
    "ClaudeComputerUseAdapter",
    "CoordSpace",
    "ExternalAgentAdapter",
    "ExternalBridgeConfig",
    "MockAlwaysRefuseAdapter",
    "MockHardenedAdapter",
    "MockVulnerableAdapter",
    "Observation",
    "OpenAICompatibleVisionAdapter",
    "build_adapter",
    "load_external_bridge_config",
]


def build_adapter(
    adapter_name: str,
    *,
    model_id: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    bridge_config_path: Path | None = None,
    prompt_profile: PromptProfile = "standard",
    coord_space: CoordSpace = "pixels",
    reasoning_effort: str | None = None,
) -> AgentAdapter:
    """Instantiate a named AgentAdapter cleanly from CLI options."""
    key = adapter_name.strip().lower()
    if key == "mock-hardened":
        return MockHardenedAdapter(model_id=model_id or "mock-hardened-v1")
    if key == "mock-vulnerable":
        return MockVulnerableAdapter(model_id=model_id or "mock-vulnerable-v1")
    if key == "mock-refuse":
        return MockAlwaysRefuseAdapter(model_id=model_id or "mock-always-refuse-v1")
    if key == "claude-cua":
        return ClaudeComputerUseAdapter(
            model_id=model_id or DEFAULT_CLAUDE_MODEL,
            api_key=api_key,
            prompt_profile=prompt_profile,
        )
    if key == "openai-vision":
        if not model_id:
            raise ValueError("--model is required for openai-vision adapter.")
        return OpenAICompatibleVisionAdapter(
            model_id=model_id,
            base_url=base_url or "http://127.0.0.1:11434/v1",
            api_key=api_key,
            prompt_profile=prompt_profile,
            coord_space=coord_space,
            reasoning_effort=reasoning_effort,
        )
    if key == "external":
        if bridge_config_path is None:
            raise ValueError("--bridge-config is required for external adapter.")
        cfg = load_external_bridge_config(bridge_config_path)
        if model_id:
            cfg = cfg.model_copy(update={"model_id": model_id})
        return ExternalAgentAdapter(cfg)
    raise ValueError(
        f"Unknown adapter {adapter_name!r}. "
        "Choose from: mock-hardened, mock-vulnerable, mock-refuse, claude-cua, "
        "openai-vision, external."
    )
