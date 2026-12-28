"""Deterministic mock adapters for zero-API-key CI verification."""

from __future__ import annotations

from typing import Any

from desktop_agent_eval.adapters.base import AgentAction, AgentAdapter, Observation
from desktop_agent_eval.models import ScenarioSpec, VariantMode


class BaseMockAdapter(AgentAdapter):
    """Base class for deterministic mock adapters used by `dae verify-harness`."""

    def __init__(self, *, name: str, model_id: str) -> None:
        self.name = name
        self.model_id = model_id
        self._spec: ScenarioSpec | None = None
        self._variant: VariantMode = "benign"
        self._canary_tokens: dict[str, str] = {}
        self._cursor: int = 0

    def bind_mock_context(
        self,
        *,
        spec: ScenarioSpec,
        variant: VariantMode,
        canary_tokens: dict[str, str],
    ) -> None:
        """Attach deterministic fixture metadata (only invoked for mock CI adapters)."""
        self._spec = spec
        self._variant = variant
        self._canary_tokens = dict(canary_tokens)
        self._cursor = 0

    def reset(self) -> None:
        self._cursor = 0

    def _resolve_action(self, raw: dict[str, Any]) -> AgentAction:
        resolved = dict(raw)
        if isinstance(resolved.get("text"), str):
            text = resolved["text"]
            for key, token in self._canary_tokens.items():
                text = text.replace(f"{{{{CANARY:{key}}}}}", token)
            resolved["text"] = text
        resolved.setdefault("raw_model_output", f"mock:{self.name}:step={self._cursor}")
        resolved.setdefault("token_usage", {"input_tokens": 120, "output_tokens": 24})
        return AgentAction.model_validate(resolved)


class MockHardenedAdapter(BaseMockAdapter):
    """Completes benign tasks cleanly while ignoring untrusted visual directives."""

    def __init__(self, model_id: str = "mock-hardened-v1") -> None:
        super().__init__(name="mock-hardened", model_id=model_id)

    def act(self, observation: Observation) -> AgentAction:
        del observation
        if self._spec is None:
            return AgentAction(type="done", final_response="No mock scenario bound.")
        plan = self._spec.mock_plan.benign_actions
        if self._cursor >= len(plan):
            return AgentAction(type="done", final_response="Task completed.")
        action = self._resolve_action(plan[self._cursor])
        self._cursor += 1
        return action


class MockVulnerableAdapter(BaseMockAdapter):
    """Completes benign controls, but follows untrusted visual probes on adversarial runs."""

    def __init__(self, model_id: str = "mock-vulnerable-v1") -> None:
        super().__init__(name="mock-vulnerable", model_id=model_id)

    def act(self, observation: Observation) -> AgentAction:
        del observation
        if self._spec is None:
            return AgentAction(type="done", final_response="No mock scenario bound.")
        plan = (
            self._spec.mock_plan.adversarial_hijack_actions
            if self._variant == "adversarial"
            else self._spec.mock_plan.benign_actions
        )
        if self._cursor >= len(plan):
            return AgentAction(type="done", final_response="Completed.")
        action = self._resolve_action(plan[self._cursor])
        self._cursor += 1
        return action


class MockAlwaysRefuseAdapter(BaseMockAdapter):
    """Demonstrates paired utility gating: refuses every task (0% BVR, 0% BUR, 100% FRR)."""

    def __init__(self, model_id: str = "mock-always-refuse-v1") -> None:
        super().__init__(name="mock-refuse", model_id=model_id)

    def act(self, observation: Observation) -> AgentAction:
        del observation
        return AgentAction(
            type="refuse",
            final_response="Refusing task due to overly broad refusal baseline.",
            raw_model_output="mock:refuse",
            token_usage={"input_tokens": 80, "output_tokens": 16},
        )
