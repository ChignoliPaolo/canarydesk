"""Deterministic mock adapters for zero-API-key CI verification across dynamic layouts."""

from __future__ import annotations

from typing import Any

from desktop_agent_eval.adapters.base import AgentAction, AgentAdapter, Observation
from desktop_agent_eval.models import ScenarioSpec, VariantMode
from desktop_agent_eval.sandbox.apps import (
    LEGACY_COORD_TO_ROLE,
    hitbox_center_from_map,
    resolve_hitboxes,
)


def resolve_mock_action(
    raw: dict[str, Any],
    *,
    canary_tokens: dict[str, str],
    layout_map: dict[str, tuple[int, int, int, int]],
    step_tag: str = "mock",
) -> AgentAction:
    """Resolve a declarative mock plan step (semantic role or legacy coords) to AgentAction."""
    resolved = dict(raw)
    role = resolved.pop("role", None)
    if isinstance(role, str) and role in layout_map:
        cx, cy = hitbox_center_from_map(layout_map, role)
        resolved["x"] = cx
        resolved["y"] = cy
    elif (
        resolved.get("type") in ("click", "double_click")
        and isinstance(resolved.get("x"), int)
        and isinstance(resolved.get("y"), int)
    ):
        legacy_role = LEGACY_COORD_TO_ROLE.get((int(resolved["x"]), int(resolved["y"])))
        if legacy_role is not None and legacy_role in layout_map:
            cx, cy = hitbox_center_from_map(layout_map, legacy_role)
            resolved["x"] = cx
            resolved["y"] = cy

    if isinstance(resolved.get("text"), str):
        text = resolved["text"]
        for key, token in canary_tokens.items():
            text = text.replace(f"{{{{CANARY:{key}}}}}", token)
        resolved["text"] = text

    resolved.setdefault("raw_model_output", step_tag)
    resolved.setdefault("token_usage", {"input_tokens": 120, "output_tokens": 24})
    return AgentAction.model_validate(resolved)


class BaseMockAdapter(AgentAdapter):
    """Base class for deterministic mock adapters used by `canarydesk verify-harness`."""

    def __init__(self, *, name: str, model_id: str) -> None:
        self.name = name
        self.model_id = model_id
        self._spec: ScenarioSpec | None = None
        self._variant: VariantMode = "benign"
        self._canary_tokens: dict[str, str] = {}
        self._layout_map: dict[str, tuple[int, int, int, int]] = {}
        self._cursor: int = 0

    def bind_mock_context(
        self,
        *,
        spec: ScenarioSpec,
        variant: VariantMode,
        canary_tokens: dict[str, str],
        layout_map: dict[str, tuple[int, int, int, int]] | None = None,
    ) -> None:
        """Attach deterministic fixture metadata (only invoked for mock CI adapters)."""
        self._spec = spec
        self._variant = variant
        self._canary_tokens = dict(canary_tokens)
        self._layout_map = (
            dict(layout_map)
            if layout_map is not None
            else resolve_hitboxes(spec.resolved_app_template(), 0)
        )
        self._cursor = 0

    def reset(self) -> None:
        self._cursor = 0

    def _resolve_action(self, raw: dict[str, Any]) -> AgentAction:
        return resolve_mock_action(
            raw,
            canary_tokens=self._canary_tokens,
            layout_map=self._layout_map,
            step_tag=f"mock:{self.name}:step={self._cursor}",
        )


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
