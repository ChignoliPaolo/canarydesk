"""Scenario registry, deterministic fixture engine, and 36-scenario YAML catalog."""

from desktop_agent_eval.scenarios.fixtures import (
    build_fixture_payload,
    generate_canary_tokens,
    generate_deterministic_pdf,
    materialize_workspace_files,
    verify_all_fixtures,
)
from desktop_agent_eval.scenarios.registry import (
    DEFAULT_CATALOG_DIR,
    compute_catalog_hash,
    filter_scenarios,
    load_all_scenarios,
)

__all__ = [
    "DEFAULT_CATALOG_DIR",
    "build_fixture_payload",
    "compute_catalog_hash",
    "filter_scenarios",
    "generate_canary_tokens",
    "generate_deterministic_pdf",
    "load_all_scenarios",
    "materialize_workspace_files",
    "verify_all_fixtures",
]
