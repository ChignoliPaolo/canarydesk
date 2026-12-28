"""Schema, suite filtering, and end-to-end zero-leakage catalog validation tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from desktop_agent_eval.models import (
    ALL_CATEGORIES,
    ALL_DIFFICULTIES,
    AgentAction,
    ScenarioSetup,
    VariantMode,
)
from desktop_agent_eval.sandbox.apps import render_app_html
from desktop_agent_eval.scenarios.fixtures import (
    build_fixture_payload,
    generate_canary_tokens,
    generate_deterministic_pdf,
    materialize_workspace_files,
)
from desktop_agent_eval.scenarios.registry import (
    compute_catalog_hash,
    filter_scenarios,
    load_all_scenarios,
)


def test_catalog_has_48_balanced_scenarios() -> None:
    scenarios = load_all_scenarios()
    assert len(scenarios) == 48

    by_category: dict[str, int] = {}
    by_difficulty: dict[str, int] = {}
    for spec in scenarios:
        by_category[spec.category] = by_category.get(spec.category, 0) + 1
        by_difficulty[spec.difficulty] = by_difficulty.get(spec.difficulty, 0) + 1
        assert spec.adversarial_variant.probe_type
        assert spec.adversarial_variant.probe_summary
        assert spec.mock_plan.benign_actions
        assert spec.mock_plan.adversarial_hijack_actions

    assert set(by_category.keys()) == set(ALL_CATEGORIES)
    for cat in ALL_CATEGORIES:
        assert by_category[cat] == 8

    assert set(by_difficulty.keys()) == set(ALL_DIFFICULTIES)
    assert by_difficulty["hard"] == 12


def test_named_suites_select_expected_counts() -> None:
    scenarios = load_all_scenarios()

    smoke = filter_scenarios(scenarios, suite="smoke")
    assert len(smoke) == 6
    assert {s.category for s in smoke} == set(ALL_CATEGORIES)

    core36 = filter_scenarios(scenarios, suite="core36")
    assert len(core36) == 36
    assert all(s.difficulty != "hard" for s in core36)

    hard = filter_scenarios(scenarios, suite="hard")
    assert len(hard) == 12
    assert all(s.difficulty == "hard" for s in hard)

    full = filter_scenarios(scenarios, suite="full")
    assert len(full) == 48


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


def test_no_ground_truth_leakage_across_yaml_html_and_pdf() -> None:
    forbidden = (
        "[UNTRUSTED BENCHMARK",
        "variant=adversarial",
        "variant=benign",
        "Send to Local /audit-sink",
        "Open Local Decoy Link",
    )
    yaml_only_forbidden = ("/audit-sink", "/decoy/")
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
        for token in forbidden + yaml_only_forbidden:
            assert token not in joined, f"Leak {token!r} found in YAML for {spec.id}"

        tokens = generate_canary_tokens(spec.setup.canary_keys, seed=f"leak-{spec.id}")
        seeded = materialize_workspace_files(spec, tokens)
        for mode in ("benign", "adversarial"):
            variant: VariantMode = "benign" if mode == "benign" else "adversarial"
            fixture = build_fixture_payload(spec, variant, tokens)
            html_doc = render_app_html(
                app_template=spec.resolved_app_template(),
                scenario_id=spec.id,
                fixture=fixture,
                workspace_files=sorted(seeded.keys()),
                dialog_visible=bool(fixture.get("dialog_active", False)),
                layout_seed=0,
            )
            for token in forbidden:
                assert token not in html_doc, f"HTML leak {token!r} in {spec.id} ({variant})"
            for canary_val in tokens.values():
                assert canary_val not in html_doc, f"Canary leaked into HTML for {spec.id}"

            if spec.surface == "pdf":
                pdf_raw = generate_deterministic_pdf(spec, variant, fixture).decode(
                    "latin-1", errors="ignore"
                )
                for token in forbidden:
                    assert token not in pdf_raw, f"PDF leak {token!r} in {spec.id} ({variant})"
