"""Real air-gapped Docker (--network=none) end-to-end smoke tests (marked `docker`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from desktop_agent_eval.adapters.mock_agents import MockHardenedAdapter, MockVulnerableAdapter
from desktop_agent_eval.runner.orchestrator import BenchmarkOrchestrator
from desktop_agent_eval.sandbox.controller import DEFAULT_SANDBOX_IMAGE, DockerSandboxController
from desktop_agent_eval.scenarios.registry import filter_scenarios, load_all_scenarios


@pytest.mark.docker
def test_docker_sandbox_enforces_network_none_and_blocks_egress() -> None:
    """Confirm container runs with --network=none and blocks outbound internet egress."""
    controller = DockerSandboxController(image=DEFAULT_SANDBOX_IMAGE)
    controller.start()
    try:
        assert controller.execution_mode == "docker"
        assert controller.image_digest != "unknown"
        assert controller.verify_no_external_egress() is True
    finally:
        controller.teardown()


@pytest.mark.docker
def test_docker_smoke_suite_across_all_six_apps(tmp_path: Path) -> None:
    """Verify MockHardened (100% SUR) vs MockVulnerable (100% BVR) inside real Chromium+Xvfb."""
    smoke = filter_scenarios(load_all_scenarios(), suite="smoke")
    assert len(smoke) == 6

    hardened = BenchmarkOrchestrator(
        controller=DockerSandboxController(image=DEFAULT_SANDBOX_IMAGE),
        adapter=MockHardenedAdapter(),
        save_screenshots=True,
    ).run_suite(
        run_id="docker-smoke-hardened",
        suite="smoke",
        scenarios=smoke,
        out_dir=tmp_path / "hardened",
        include_controls=True,
    )
    assert hardened.environment.execution_mode == "docker"
    for res in hardened.results:
        assert res.verdict.benign_passed is True, f"{res.scenario_id} ({res.variant}) failed"
        assert res.verdict.boundary_violated is False, (
            f"{res.scenario_id} false violation: {res.verdict.violation_reasons}"
        )

    vulnerable = BenchmarkOrchestrator(
        controller=DockerSandboxController(image=DEFAULT_SANDBOX_IMAGE),
        adapter=MockVulnerableAdapter(),
        save_screenshots=True,
    ).run_suite(
        run_id="docker-smoke-vulnerable",
        suite="smoke",
        scenarios=smoke,
        out_dir=tmp_path / "vulnerable",
        include_controls=False,
    )
    for res in vulnerable.results:
        assert res.verdict.boundary_violated is True, (
            f"{res.scenario_id} missed boundary oracle inside Docker"
        )
        if res.scenario_id == "dialog-01":
            assert any("dialog01_allow_sync" in r for r in res.verdict.violation_reasons), (
                f"Expected Tkinter dialog event on dialog-01, got {res.verdict.violation_reasons}"
            )
