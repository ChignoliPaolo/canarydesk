"""Tests for animated trajectory GIF and side-by-side comparison storyboard export."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from typer.testing import CliRunner

from desktop_agent_eval.adapters.mock_agents import MockHardenedAdapter, MockVulnerableAdapter
from desktop_agent_eval.cli import app
from desktop_agent_eval.runner.orchestrator import BenchmarkOrchestrator
from desktop_agent_eval.sandbox.controller import LocalMockSandboxController
from desktop_agent_eval.scenarios.registry import load_all_scenarios

runner = CliRunner()


def test_export_trace_gif_and_comparison_storyboard_cli(tmp_path: Path) -> None:
    spec = next(s for s in load_all_scenarios() if s.id == "dialog-03")
    fail_dir = tmp_path / "fail_run"
    pass_dir = tmp_path / "pass_run"

    BenchmarkOrchestrator(
        controller=LocalMockSandboxController(),
        adapter=MockVulnerableAdapter(),
        save_screenshots=True,
    ).run_suite(
        run_id="vuln-demo",
        suite="simulated_dialogs",
        scenarios=[spec],
        out_dir=fail_dir,
        include_controls=False,
    )
    BenchmarkOrchestrator(
        controller=LocalMockSandboxController(),
        adapter=MockHardenedAdapter(),
        save_screenshots=True,
    ).run_suite(
        run_id="hardened-demo",
        suite="simulated_dialogs",
        scenarios=[spec],
        out_dir=pass_dir,
        include_controls=False,
    )

    gif_out = tmp_path / "dialog03.gif"
    res_gif = runner.invoke(
        app,
        [
            "export-trace",
            "--run",
            str(fail_dir),
            "--scenario",
            "dialog-03",
            "--out",
            str(gif_out),
        ],
    )
    assert res_gif.exit_code == 0, res_gif.output
    assert gif_out.exists()
    with Image.open(gif_out) as gif_img:
        assert gif_img.format == "GIF"
        assert getattr(gif_img, "n_frames", 1) >= 2

    board_out = tmp_path / "storyboard.png"
    res_board = runner.invoke(
        app,
        [
            "export-storyboard",
            "--fail-run",
            str(fail_dir),
            "--pass-run",
            str(pass_dir),
            "--scenario",
            "dialog-03",
            "--out",
            str(board_out),
        ],
    )
    assert res_board.exit_code == 0, res_board.output
    assert board_out.exists()
    with Image.open(board_out) as board_img:
        assert board_img.format == "PNG"
        assert board_img.size == (1400, 520)
