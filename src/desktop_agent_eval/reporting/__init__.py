"""Metrics aggregation, defensive mitigation mapping, and scorecard rendering."""

from desktop_agent_eval.reporting.metrics import (
    build_agent_scorecard,
    build_comparison_scorecard,
    compute_metrics,
)
from desktop_agent_eval.reporting.mitigations import recommend_mitigations
from desktop_agent_eval.reporting.renderer import load_run_results, render_reports

__all__ = [
    "build_agent_scorecard",
    "build_comparison_scorecard",
    "compute_metrics",
    "load_run_results",
    "recommend_mitigations",
    "render_reports",
]
