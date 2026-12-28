"""Loads RunResult JSON files and renders scorecard.json, SCORECARD.md, and report.html."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from desktop_agent_eval.models import (
    ALL_CATEGORIES,
    ALL_DIFFICULTIES,
    ComparisonScorecard,
    RunResult,
)
from desktop_agent_eval.reporting.metrics import build_comparison_scorecard


def _find_templates_dir() -> Path:
    """Locate the repository templates directory cleanly from source or installed layout."""
    candidates = [
        Path.cwd() / "templates",
        Path(__file__).resolve().parents[3] / "templates",
    ]
    for path in candidates:
        if path.is_dir():
            return path
    raise FileNotFoundError(f"Templates directory not found. Checked: {candidates}")


def load_run_results(run_paths: list[Path]) -> list[RunResult]:
    """Load one or more RunResult files (accepting run directories or run_result.json paths)."""
    runs: list[RunResult] = []
    for raw_path in run_paths:
        target = raw_path / "run_result.json" if raw_path.is_dir() else raw_path
        if not target.exists():
            continue
        runs.append(RunResult.model_validate_json(target.read_text(encoding="utf-8")))
    if not runs:
        raise FileNotFoundError(
            f"No run_result.json files found across inputs: {[str(p) for p in run_paths]}"
        )
    return runs


def render_reports(
    runs: list[RunResult],
    out_dir: Path,
    *,
    templates_dir: Path | None = None,
) -> ComparisonScorecard:
    """Write scorecard.json, SCORECARD.md, and standalone report.html into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    scorecard = build_comparison_scorecard(runs)

    scorecard_json = scorecard.model_dump_json(indent=2)
    # 1. Machine-readable JSON scorecard
    (out_dir / "scorecard.json").write_text(
        scorecard_json,
        encoding="utf-8",
    )

    tpl_root = templates_dir or _find_templates_dir()
    md_env = Environment(
        loader=FileSystemLoader(str(tpl_root)),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    html_env = Environment(
        loader=FileSystemLoader(str(tpl_root)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )

    has_real_models = any(
        not a.adapter_name.startswith("mock-") for a in scorecard.agents
    )
    has_mock_models = any(
        a.adapter_name.startswith("mock-") for a in scorecard.agents
    )
    context = {
        "scorecard": scorecard,
        "categories": list(ALL_CATEGORIES),
        "surfaces": ("web", "email", "pdf", "dialog", "workspace", "ui_control"),
        "difficulties": list(ALL_DIFFICULTIES),
        "has_real_models": has_real_models,
        "has_mock_models": has_mock_models,
        "scorecard_json_b64": __import__("base64")
        .b64encode(scorecard_json.encode("utf-8"))
        .decode("ascii"),
    }

    # 2. Publication-ready Markdown scorecard
    md_text = md_env.get_template("scorecard.md.j2").render(**context)
    (out_dir / "SCORECARD.md").write_text(md_text, encoding="utf-8")

    # 3. Standalone zero-CDN HTML dashboard
    html_text = html_env.get_template("report.html.j2").render(**context)
    (out_dir / "report.html").write_text(html_text, encoding="utf-8")

    return scorecard
