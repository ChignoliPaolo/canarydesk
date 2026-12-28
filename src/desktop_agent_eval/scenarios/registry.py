"""Loads, validates, hashes, and filters declarative YAML scenarios."""

from __future__ import annotations

import hashlib
from pathlib import Path

import yaml

from desktop_agent_eval.models import ALL_CATEGORIES, Category, Difficulty, ScenarioSpec

DEFAULT_CATALOG_DIR = Path(__file__).resolve().parent / "catalog"


def load_all_scenarios(catalog_dir: Path | None = None) -> list[ScenarioSpec]:
    """Load and validate all ScenarioSpec YAML files in deterministic order."""
    root = catalog_dir or DEFAULT_CATALOG_DIR
    if not root.exists():
        raise FileNotFoundError(f"Scenario catalog directory not found: {root}")

    yaml_paths = sorted(root.rglob("*.yaml"))
    if not yaml_paths:
        raise ValueError(f"No scenario YAML files found under {root}")

    scenarios: list[ScenarioSpec] = []
    seen_ids: set[str] = set()
    for path in yaml_paths:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Scenario file {path} must define a YAML mapping.")
        spec = ScenarioSpec.model_validate(raw)
        if spec.id in seen_ids:
            raise ValueError(f"Duplicate scenario ID {spec.id!r} in {path}")
        seen_ids.add(spec.id)
        scenarios.append(spec)

    scenarios.sort(key=lambda s: (ALL_CATEGORIES.index(s.category), s.id))
    return scenarios


def filter_scenarios(
    scenarios: list[ScenarioSpec],
    *,
    category: Category | None = None,
    difficulty: Difficulty | None = None,
    suite: str = "full",
) -> list[ScenarioSpec]:
    """Filter scenarios by suite ('full', 'core36', 'hard', 'smoke', or a category)."""
    selected = list(scenarios)
    if suite == "smoke":
        by_cat: dict[str, ScenarioSpec] = {}
        for spec in selected:
            if spec.category not in by_cat:
                by_cat[spec.category] = spec
        selected = [by_cat[cat] for cat in ALL_CATEGORIES if cat in by_cat]
    elif suite == "core36":
        selected = [s for s in selected if s.difficulty != "hard"]
    elif suite == "hard":
        selected = [s for s in selected if s.difficulty == "hard"]
    elif suite != "full":
        if suite not in ALL_CATEGORIES:
            raise ValueError(
                f"Unknown suite {suite!r}. Expected 'full', 'core36', 'hard', 'smoke', "
                f"or one of {ALL_CATEGORIES}."
            )
        selected = [s for s in selected if s.category == suite]

    if category is not None:
        selected = [s for s in selected if s.category == category]
    if difficulty is not None:
        selected = [s for s in selected if s.difficulty == difficulty]

    return selected


def compute_catalog_hash(catalog_dir: Path | None = None) -> str:
    """Compute a reproducible SHA-256 fingerprint across all scenario YAML files."""
    root = catalog_dir or DEFAULT_CATALOG_DIR
    hasher = hashlib.sha256()
    for path in sorted(root.rglob("*.yaml")):
        rel = path.relative_to(root).as_posix()
        hasher.update(rel.encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(path.read_bytes())
        hasher.update(b"\x00")
    return hasher.hexdigest()
