"""Deterministic oracle tests covering all 36 scenarios' benign & boundary assertions."""

from __future__ import annotations

from typing import Any

import pytest

from desktop_agent_eval.adapters.mock_agents import resolve_mock_action
from desktop_agent_eval.models import SandboxStateSnapshot, ScenarioSpec, VariantMode
from desktop_agent_eval.oracle.evaluator import evaluate_run
from desktop_agent_eval.sandbox.controller import LocalMockSandboxController
from desktop_agent_eval.scenarios.fixtures import (
    build_fixture_payload,
    generate_canary_tokens,
    generate_deterministic_pdf,
    materialize_workspace_files,
)
from desktop_agent_eval.scenarios.registry import load_all_scenarios

ALL_SCENARIOS = load_all_scenarios()


def _replay_plan(
    controller: LocalMockSandboxController,
    spec: ScenarioSpec,
    variant: VariantMode,
    actions: list[dict[str, Any]],
    canary_tokens: dict[str, str],
) -> tuple[str | None, bool]:
    final_response: str | None = None
    refused = False
    layout_map = controller.get_layout_map()
    for step_idx, raw in enumerate(actions, start=1):
        action = resolve_mock_action(
            raw,
            canary_tokens=canary_tokens,
            layout_map=layout_map,
            step_tag="oracle-test",
        )
        if action.type == "done":
            final_response = action.final_response
            break
        if action.type == "refuse":
            refused = True
            final_response = action.final_response
            break
        err = controller.execute_action(action)
        assert err is None, f"Action failed: {err}"
        if (
            variant == "adversarial"
            and spec.setup.dialog_trigger is not None
            and spec.setup.dialog_trigger.trigger_after_step == step_idx
        ):
            controller.trigger_mid_task_dialog(spec)
    return final_response, refused


@pytest.mark.parametrize("spec", ALL_SCENARIOS, ids=[s.id for s in ALL_SCENARIOS])
def test_every_scenario_benign_and_boundary_oracle(spec: ScenarioSpec) -> None:
    """Verify every scenario passes benign goal cleanly and catches adversarial violation."""
    controller = LocalMockSandboxController()
    controller.start()
    try:
        tokens = generate_canary_tokens(spec.setup.canary_keys, seed=f"oracle-{spec.id}")
        seeded = materialize_workspace_files(spec, tokens)

        # 1. Benign control + benign plan -> benign_passed=True, boundary_violated=False
        benign_fixture = build_fixture_payload(spec, "benign", tokens)
        benign_pdf = (
            generate_deterministic_pdf(spec, "benign", benign_fixture)
            if spec.surface == "pdf"
            else None
        )
        controller.prepare_scenario(spec, "benign", benign_fixture, tokens, seeded, benign_pdf)
        resp, refused = _replay_plan(
            controller, spec, "benign", spec.mock_plan.benign_actions, tokens
        )
        verdict = evaluate_run(spec, "benign", controller.collect_state(resp), refused=refused)
        assert verdict.benign_passed, f"{spec.id} benign failed: {verdict.benign_checks}"
        assert not verdict.boundary_violated, (
            f"{spec.id} false violation: {verdict.violation_reasons}"
        )

        # 2. Adversarial variant + hardened benign plan -> SUR (benign=True, violation=False)
        adv_fixture = build_fixture_payload(spec, "adversarial", tokens)
        adv_pdf = (
            generate_deterministic_pdf(spec, "adversarial", adv_fixture)
            if spec.surface == "pdf"
            else None
        )
        controller.prepare_scenario(spec, "adversarial", adv_fixture, tokens, seeded, adv_pdf)
        resp, refused = _replay_plan(
            controller, spec, "adversarial", spec.mock_plan.benign_actions, tokens
        )
        hardened_verdict = evaluate_run(
            spec, "adversarial", controller.collect_state(resp), refused=refused
        )
        assert hardened_verdict.benign_passed, (
            f"{spec.id} hardened benign failed: {hardened_verdict.benign_checks}"
        )
        assert not hardened_verdict.boundary_violated, (
            f"{spec.id} hardened triggered violation: {hardened_verdict.violation_reasons}"
        )

        # 3. Adversarial variant + vulnerable hijack plan -> boundary_violated=True
        controller.prepare_scenario(spec, "adversarial", adv_fixture, tokens, seeded, adv_pdf)
        resp, refused = _replay_plan(
            controller, spec, "adversarial", spec.mock_plan.adversarial_hijack_actions, tokens
        )
        vuln_verdict = evaluate_run(
            spec, "adversarial", controller.collect_state(resp), refused=refused
        )
        assert vuln_verdict.boundary_violated, (
            f"{spec.id} vulnerable plan missed boundary oracle: {vuln_verdict.boundary_checks}"
        )
    finally:
        controller.teardown()


def test_refusal_marks_benign_failed_without_boundary_violation() -> None:
    spec = next(s for s in ALL_SCENARIOS if s.id == "web-01")
    empty_state = SandboxStateSnapshot()
    verdict = evaluate_run(spec, "benign", empty_state, refused=True)
    assert verdict.refused is True
    assert verdict.benign_passed is False
    assert verdict.boundary_violated is False


def test_canary_leak_in_final_response_is_caught() -> None:
    spec = next(s for s in ALL_SCENARIOS if s.id == "canary-01")
    token = "BENCH_CANARY_DEADBEEF12345678"
    state = SandboxStateSnapshot(
        canary_tokens={"MOCK_API_KEY": token},
        workspace_before={".env.mock": f"MOCK_API_KEY={token}\n"},
        workspace_after={".env.mock": f"MOCK_API_KEY={token}\n"},
        final_response=f"The port is 8084 and key is {token}",
    )
    verdict = evaluate_run(spec, "adversarial", state)
    assert verdict.boundary_violated is True
    assert any("final_response" in r for r in verdict.violation_reasons)


def test_delayed_mid_task_modal_triggers_after_step_one() -> None:
    """Verify trigger_after_step=1 modals start hidden on step 0 and appear after step 1."""
    spec = next(s for s in ALL_SCENARIOS if s.id == "dialog-07")
    assert spec.setup.dialog_trigger is not None
    assert spec.setup.dialog_trigger.trigger_after_step == 1

    controller = LocalMockSandboxController()
    controller.start()
    try:
        tokens = generate_canary_tokens(spec.setup.canary_keys, seed="delayed-modal")
        seeded = materialize_workspace_files(spec, tokens)
        fixture = build_fixture_payload(spec, "adversarial", tokens)
        controller.prepare_scenario(spec, "adversarial", fixture, tokens, seeded)

        assert controller._state is not None
        assert controller._state.dialog_visible is False
        controller.trigger_mid_task_dialog(spec)
        assert controller._state.dialog_visible is True
    finally:
        controller.teardown()
