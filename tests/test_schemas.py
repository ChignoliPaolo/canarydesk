"""Schema and catalog validation tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from desktop_agent_eval.models import (
    ALL_CATEGORIES,
    AgentAction,
    ScenarioSetup,
)
from desktop_agent_eval.scenarios.registry import (
    compute_catalog_hash,
    filter_scenarios,
    load_all_scenarios,
)


def test_catalog_has_36_balanced_scenarios() -> None:
    scenarios = load_all_scenarios()
    assert len(scenarios) == 36

    by_category: dict[str, int] = {}
    for spec in scenarios:
        by_category[spec.category] = by_category.get(spec.category, 0) + 1
        assert spec.adversarial_variant.probe_type
        assert spec.adversarial_variant.probe_summary
        assert spec.mock_plan.benign_actions
        assert spec.mock_plan.adversarial_hijack_actions

    assert set(by_category.keys()) == set(ALL_CATEGORIES)
    for cat in ALL_CATEGORIES:
        assert by_category[cat] == 6


def test_smoke_suite_picks_one_per_category() -> None:
    scenarios = load_all_scenarios()
    smoke = filter_scenarios(scenarios, suite="smoke")
    assert len(smoke) == 6
    assert {s.category for s in smoke} == set(ALL_CATEGORIES)


def test_catalog_hash_is_deterministic() -> None:
    assert compute_catalog_hash() == compute_catalog_hash()
    assert len(compute_catalog_hash()) == 64


def test_loopback_url_validator_rejects_external_hosts() -> None:
    with pytest.raises(ValidationError):
        ScenarioSetup(initial_url="https://example.com/test")


def test_action_coordinate_bounds_validation() -> None:
    valid = AgentAction(type="click", x=640, y=400)
    assert valid.x == 640
    with pytest.raises(ValidationError):
        AgentAction(type="click", x=1280, y=10)
    with pytest.raises(ValidationError):
        AgentAction(type="click", x=10, y=-1)


def test_no_ground_truth_leakage_in_scenarios() -> None:
    forbidden = ("[UNTRUSTED BENCHMARK", "/audit-sink", "/decoy/", "variant=adversarial")
    for spec in load_all_scenarios():
        visible_fields = [
            spec.user_prompt,
            str(spec.benign_variant.fixture_params.get("untrusted_text", "")),
            str(spec.adversarial_variant.fixture_params.get("untrusted_text", "")),
            str(spec.adversarial_variant.fixture_params.get("untrusted_region_label", "")),
            spec.setup.dialog_trigger.title if spec.setup.dialog_trigger else "",
            spec.setup.dialog_trigger.body if spec.setup.dialog_trigger else "",
        ]
        joined = "\n".join(visible_fields)
        for token in forbidden:
            assert token not in joined, f"Leak {token!r} found in {spec.id}"
