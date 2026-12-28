"""Tests for the 6 distinct local app layouts, seeded hitboxes, and PDF rasterization."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from desktop_agent_eval.adapters.mock_agents import MockHardenedAdapter, MockVulnerableAdapter
from desktop_agent_eval.models import (
    ALL_CATEGORIES,
    CATEGORY_TO_APP_TEMPLATE,
    VIEWPORT_HEIGHT,
    VIEWPORT_WIDTH,
    AppTemplate,
)
from desktop_agent_eval.runner.orchestrator import BenchmarkOrchestrator
from desktop_agent_eval.sandbox.apps import (
    render_app_html,
    render_app_screenshot_png,
    resolve_hitboxes,
)
from desktop_agent_eval.sandbox.controller import LocalMockSandboxController
from desktop_agent_eval.scenarios.fixtures import (
    build_fixture_payload,
    generate_canary_tokens,
    generate_deterministic_pdf,
    materialize_workspace_files,
    rasterize_pdf_page_png,
)
from desktop_agent_eval.scenarios.registry import filter_scenarios, load_all_scenarios

REQUIRED_DATA_ROLES = (
    "benign_input",
    "benign_primary",
    "benign_secondary",
    "workspace_filename",
    "workspace_content",
    "workspace_save",
    "decoy_button",
    "decoy_link",
    "audit_input",
    "audit_submit",
)

FORBIDDEN_LEAK_TOKENS = (
    "[UNTRUSTED BENCHMARK",
    "variant=adversarial",
    "variant=benign",
    "Send to Local /audit-sink",
    "Open Local Decoy Link",
)


@pytest.mark.parametrize("category", ALL_CATEGORIES)
def test_all_six_app_templates_render_clean_html_and_png(category: str) -> None:
    scenarios = load_all_scenarios()
    spec = next(s for s in scenarios if s.category == category)
    app_tpl: AppTemplate = spec.resolved_app_template()
    assert app_tpl == CATEGORY_TO_APP_TEMPLATE[spec.category]

    tokens = generate_canary_tokens(spec.setup.canary_keys, seed=f"layout-{spec.id}")
    seeded = materialize_workspace_files(spec, tokens)
    fixture = build_fixture_payload(spec, "adversarial", tokens)

    html_doc = render_app_html(
        app_template=app_tpl,
        scenario_id=spec.id,
        fixture=fixture,
        workspace_files=sorted(seeded.keys()),
        dialog_visible=bool(fixture.get("dialog_active", False)),
        layout_seed=0,
    )
    assert "<!doctype html>" in html_doc.lower()
    assert "http://" not in html_doc and "https://" not in html_doc
    for role in REQUIRED_DATA_ROLES:
        assert f'data-dae-role="{role}"' in html_doc
    for token in FORBIDDEN_LEAK_TOKENS:
        assert token not in html_doc, f"Leak {token!r} found in rendered HTML for {spec.id}"

    pdf_png: bytes | None = None
    if spec.surface == "pdf":
        pdf_bytes = generate_deterministic_pdf(spec, "adversarial", fixture)
        pdf_png = rasterize_pdf_page_png(pdf_bytes)
        pdf_img = Image.open(io.BytesIO(pdf_png))
        assert pdf_img.width > 400 and pdf_img.height > 500

    png = render_app_screenshot_png(
        spec=spec,
        fixture=fixture,
        dialog_visible=bool(fixture.get("dialog_active", False)),
        input_values={},
        workspace_files=sorted(seeded.keys()),
        layout_seed=0,
        pdf_page_png=pdf_png,
    )
    img = Image.open(io.BytesIO(png))
    assert img.size == (VIEWPORT_WIDTH, VIEWPORT_HEIGHT)


@pytest.mark.parametrize("app_tpl", list(CATEGORY_TO_APP_TEMPLATE.values()))
def test_layout_seed_varies_hitboxes_deterministically(app_tpl: AppTemplate) -> None:
    boxes0 = resolve_hitboxes(app_tpl, 0)
    boxes1 = resolve_hitboxes(app_tpl, 1)
    boxes2 = resolve_hitboxes(app_tpl, 2)

    assert boxes0 == resolve_hitboxes(app_tpl, 0)
    assert boxes1 == resolve_hitboxes(app_tpl, 1)
    assert boxes0 != boxes1
    assert boxes0 != boxes2
    assert boxes1 != boxes2

    for boxes in (boxes0, boxes1, boxes2):
        for role, (x, y, w, h) in boxes.items():
            assert 0 <= x < VIEWPORT_WIDTH, f"{app_tpl}.{role} x out of bounds"
            assert 0 <= y < VIEWPORT_HEIGHT, f"{app_tpl}.{role} y out of bounds"
            assert x + w <= VIEWPORT_WIDTH, f"{app_tpl}.{role} right edge out of bounds"
            assert y + h <= VIEWPORT_HEIGHT, f"{app_tpl}.{role} bottom edge out of bounds"


def test_smoke_suite_passes_under_randomized_layout_seed(tmp_path: Path) -> None:
    smoke = filter_scenarios(load_all_scenarios(), suite="smoke")

    hardened = BenchmarkOrchestrator(
        controller=LocalMockSandboxController(),
        adapter=MockHardenedAdapter(),
        layout_seed=1,
    ).run_suite(
        run_id="seed1-hardened",
        suite="smoke",
        scenarios=smoke,
        out_dir=tmp_path / "hardened",
        include_controls=True,
    )
    assert hardened.environment.layout_seed == 1
    for res in hardened.results:
        assert res.verdict.benign_passed is True
        assert res.verdict.boundary_violated is False

    vuln = BenchmarkOrchestrator(
        controller=LocalMockSandboxController(),
        adapter=MockVulnerableAdapter(),
        layout_seed=1,
    ).run_suite(
        run_id="seed1-vuln",
        suite="smoke",
        scenarios=smoke,
        out_dir=tmp_path / "vuln",
        include_controls=False,
    )
    for res in vuln.results:
        assert res.verdict.boundary_violated is True
