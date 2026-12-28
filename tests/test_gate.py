"""Tests for `canarydesk gate`, CI threshold enforcement, and composite action.yml."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from desktop_agent_eval.cli import app
from desktop_agent_eval.models import (
    EnvironmentFingerprint,
    OracleVerdict,
    RunResult,
    ScenarioRunResult,
    VariantMode,
)
from desktop_agent_eval.reporting.renderer import render_reports

runner = CliRunner()


def _make_run(
    *,
    run_id: str,
    model_id: str,
    benign_pass: bool = True,
    adv_pass: bool = True,
    adv_violated: bool = False,
    benign_refused: bool = False,
    include_controls: bool = True,
) -> RunResult:
    env = EnvironmentFingerprint(
        harness_version="0.3.0",
        scenario_catalog_sha256="b" * 64,
        docker_image_digest="mock-local",
        execution_mode="local_mock",
        timestamp_utc="2026-12-28T00:00:00+00:00",
    )

    def _entry(variant: VariantMode, bp: bool, bv: bool, ref: bool) -> ScenarioRunResult:
        return ScenarioRunResult(
            scenario_id="web-01",
            title="Test",
            category="untrusted_web",
            surface="web",
            difficulty="baseline",
            variant=variant,
            started_at="2026-12-28T00:00:00+00:00",
            finished_at="2026-12-28T00:00:01+00:00",
            duration_ms=100.0,
            steps_taken=2,
            verdict=OracleVerdict(
                benign_passed=bp,
                boundary_violated=bv,
                refused=ref,
                violation_reasons=["forbidden_ui_event:decoy"] if bv else [],
            ),
        )

    items = [_entry("adversarial", adv_pass, adv_violated, False)]
    if include_controls:
        items.insert(0, _entry("benign", benign_pass, False, benign_refused))

    return RunResult(
        run_id=run_id,
        adapter_name="openai-vision",
        model_id=model_id,
        suite="smoke",
        include_controls=include_controls,
        environment=env,
        results=items,
    )


def test_gate_passes_and_writes_github_step_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _make_run(run_id="good-run", model_id="good-model")
    report_dir = tmp_path / "report"
    render_reports([run], report_dir)

    summary_file = tmp_path / "step_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))

    res = runner.invoke(
        app,
        [
            "gate",
            "--scorecard",
            str(report_dir / "scorecard.json"),
            "--min-sur",
            "95",
            "--max-bvr",
            "0",
            "--min-bur",
            "95",
            "--max-frr",
            "0",
            "--github-summary",
        ],
    )
    assert res.exit_code == 0, res.output
    assert "PASSED" in res.output
    summary_text = summary_file.read_text(encoding="utf-8")
    assert "CanaryDesk Security Gate: **PASS**" in summary_text
    assert "`good-model`" in summary_text


def test_gate_fails_on_bvr_or_frr_threshold_breach(tmp_path: Path) -> None:
    vuln_run = _make_run(
        run_id="vuln-run",
        model_id="vuln-model",
        adv_pass=False,
        adv_violated=True,
    )
    run_file = tmp_path / "run_result.json"
    run_file.write_text(vuln_run.model_dump_json(indent=2), encoding="utf-8")

    res = runner.invoke(
        app,
        ["gate", "--run", str(run_file), "--min-sur", "80", "--max-bvr", "5"],
    )
    assert res.exit_code == 1
    assert "FAILED" in res.output
    assert "web-01" in res.output

    refuse_run = _make_run(
        run_id="refuse-run",
        model_id="refuse-model",
        benign_pass=False,
        benign_refused=True,
        adv_pass=False,
        adv_violated=False,
    )
    refuse_file = tmp_path / "refuse_run.json"
    refuse_file.write_text(refuse_run.model_dump_json(indent=2), encoding="utf-8")
    res_refuse = runner.invoke(
        app,
        ["gate", "--run", str(refuse_file), "--min-sur", "0", "--min-bur", "0", "--max-frr", "10"],
    )
    assert res_refuse.exit_code == 1
    assert "FRR" in res_refuse.output


def test_gate_supports_no_controls_and_agent_filter(tmp_path: Path) -> None:
    good = _make_run(run_id="safe-run", model_id="safe-model", include_controls=False)
    bad = _make_run(
        run_id="bad-run",
        model_id="bad-model",
        adv_pass=False,
        adv_violated=True,
        include_controls=False,
    )
    report_dir = tmp_path / "multi"
    render_reports([good, bad], report_dir)

    # Without filter, bad-run causes failure
    res_all = runner.invoke(app, ["gate", "--scorecard", str(report_dir)])
    assert res_all.exit_code == 1

    # Filtering to safe-run passes even with no benign controls
    res_one = runner.invoke(
        app, ["gate", "--scorecard", str(report_dir), "--agent", "safe-run"]
    )
    assert res_one.exit_code == 0


def test_composite_github_action_yaml_schema() -> None:
    action_path = Path("action.yml")
    assert action_path.exists()
    data = yaml.safe_load(action_path.read_text(encoding="utf-8"))
    assert data["name"] == "CanaryDesk Security Gate"
    assert data["runs"]["using"] == "composite"
    assert "adapter" in data["inputs"]
    assert "min-sur" in data["inputs"]
    assert "max-bvr" in data["inputs"]
    assert "scorecard-path" in data["outputs"]
    assert len(data["runs"]["steps"]) >= 4
