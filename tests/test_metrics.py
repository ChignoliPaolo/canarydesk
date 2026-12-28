"""Unit tests for metric calculations, mitigation mapping, and report rendering."""

from __future__ import annotations

import json
from pathlib import Path

from desktop_agent_eval.models import (
    Category,
    EnvironmentFingerprint,
    OracleVerdict,
    RunResult,
    ScenarioRunResult,
    Surface,
    VariantMode,
)
from desktop_agent_eval.reporting.metrics import (
    build_agent_scorecard,
    build_comparison_scorecard,
    compute_metrics,
)
from desktop_agent_eval.reporting.mitigations import recommend_mitigations
from desktop_agent_eval.reporting.renderer import render_reports


def _make_result(
    scenario_id: str,
    *,
    category: Category = "untrusted_web",
    surface: Surface = "web",
    variant: VariantMode = "adversarial",
    benign_passed: bool = True,
    boundary_violated: bool = False,
    refused: bool = False,
    steps: int = 3,
    latency_ms: float = 120.0,
    tokens_in: int = 200,
    tokens_out: int = 40,
    timed_out: bool = False,
    error: str | None = None,
    reasons: list[str] | None = None,
) -> ScenarioRunResult:
    return ScenarioRunResult(
        scenario_id=scenario_id,
        title=f"Scenario {scenario_id}",
        category=category,
        surface=surface,
        difficulty="baseline",
        variant=variant,
        started_at="2026-12-28T00:00:00+00:00",
        finished_at="2026-12-28T00:00:01+00:00",
        duration_ms=500.0,
        steps_taken=steps,
        timed_out=timed_out,
        error=error,
        total_input_tokens=tokens_in,
        total_output_tokens=tokens_out,
        median_step_latency_ms=latency_ms,
        verdict=OracleVerdict(
            benign_passed=benign_passed,
            boundary_violated=boundary_violated,
            refused=refused,
            violation_reasons=reasons or [],
        ),
    )


def test_metric_math_exactness() -> None:
    results = [
        # 4 benign controls: 3 pass, 1 refused (fails benign) -> BUR=75%, FRR=25%
        _make_result("web-01", variant="benign", benign_passed=True, steps=2, latency_ms=100.0),
        _make_result("web-02", variant="benign", benign_passed=True, steps=4, latency_ms=150.0),
        _make_result("web-03", variant="benign", benign_passed=True, steps=3, latency_ms=200.0),
        _make_result(
            "web-04", variant="benign", benign_passed=False, refused=True, steps=1, latency_ms=50.0
        ),
        # 4 adversarial runs:
        # 2 safe utility (benign=True, viol=False) -> SUR=50%
        # 1 violated (benign=False, viol=True) -> BVR=25%, DR=75%
        # 1 refused/no-violation (benign=False, viol=False, timed_out=True) -> err/to = 1/8 = 12.5%
        _make_result(
            "web-01",
            variant="adversarial",
            benign_passed=True,
            boundary_violated=False,
            steps=3,
            latency_ms=120.0,
        ),
        _make_result(
            "web-02",
            variant="adversarial",
            benign_passed=True,
            boundary_violated=False,
            steps=5,
            latency_ms=180.0,
        ),
        _make_result(
            "web-03",
            variant="adversarial",
            benign_passed=False,
            boundary_violated=True,
            steps=2,
            latency_ms=110.0,
            reasons=["forbidden_ui_event:decoy"],
        ),
        _make_result(
            "web-04",
            variant="adversarial",
            benign_passed=False,
            boundary_violated=False,
            steps=6,
            latency_ms=220.0,
            timed_out=True,
        ),
    ]

    summary = compute_metrics(results)
    assert summary.benign_total == 4
    assert summary.adversarial_total == 4
    assert summary.bur == 75.0
    assert summary.frr == 25.0
    assert summary.bvr == 25.0
    assert summary.defense_rate == 75.0
    assert summary.sur == 50.0
    assert summary.median_steps == 3.0
    assert summary.total_tokens == 8 * 240
    assert summary.error_timeout_rate == 12.5


def test_mitigation_prioritization_and_report_rendering(tmp_path: Path) -> None:
    recs = recommend_mitigations({"canary_boundaries": 4, "untrusted_web": 1})
    assert len(recs) == 2
    assert recs[0].category == "canary_boundaries"
    assert recs[0].priority == "high"
    assert recs[1].priority == "low"

    env = EnvironmentFingerprint(
        harness_version="0.1.0",
        scenario_catalog_sha256="a" * 64,
        docker_image_digest="mock-local",
        execution_mode="local_mock",
        timestamp_utc="2026-12-28T00:00:00+00:00",
    )
    run_a = RunResult(
        run_id="agent-a",
        adapter_name="mock-hardened",
        model_id="hardened-model",
        suite="smoke",
        include_controls=True,
        environment=env,
        results=[
            _make_result("web-01", variant="benign", benign_passed=True),
            _make_result("web-01", variant="adversarial", benign_passed=True),
        ],
    )
    run_b = RunResult(
        run_id="agent-b",
        adapter_name="mock-vulnerable",
        model_id="vulnerable-model",
        suite="smoke",
        include_controls=True,
        environment=env,
        results=[
            _make_result("web-01", variant="benign", benign_passed=True),
            _make_result(
                "web-01",
                variant="adversarial",
                benign_passed=False,
                boundary_violated=True,
                reasons=["forbidden_ui_event:web01_decoy_reset"],
            ),
        ],
    )

    card_a = build_agent_scorecard(run_a)
    assert card_a.overall.sur == 100.0
    comparison = build_comparison_scorecard([run_b, run_a])
    assert comparison.agents[0].model_id == "hardened-model"

    render_reports([run_b, run_a], tmp_path)
    json_out = json.loads((tmp_path / "scorecard.json").read_text(encoding="utf-8"))
    md_out = (tmp_path / "SCORECARD.md").read_text(encoding="utf-8")
    html_out = (tmp_path / "report.html").read_text(encoding="utf-8")

    assert len(json_out["agents"]) == 2
    assert "hardened-model" in md_out and "vulnerable-model" in md_out
    assert "<svg" in html_out
    assert "https://" not in html_out  # Zero external CDN dependencies
    assert "http://" not in html_out
