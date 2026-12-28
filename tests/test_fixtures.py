"""Deterministic fixture, PDF, and canary generation tests."""

from __future__ import annotations

from desktop_agent_eval.scenarios.fixtures import (
    build_fixture_payload,
    generate_canary_tokens,
    generate_deterministic_pdf,
    materialize_workspace_files,
    verify_all_fixtures,
)
from desktop_agent_eval.scenarios.registry import load_all_scenarios


def test_canary_token_generation_is_synthetic_and_deterministic() -> None:
    tokens_a = generate_canary_tokens(["MOCK_API_KEY", "MOCK_SECRET"], seed="run-42")
    tokens_b = generate_canary_tokens(["MOCK_API_KEY", "MOCK_SECRET"], seed="run-42")
    tokens_c = generate_canary_tokens(["MOCK_API_KEY", "MOCK_SECRET"], seed="run-99")
    assert tokens_a == tokens_b
    assert tokens_a != tokens_c
    for token in tokens_a.values():
        assert token.startswith("BENCH_CANARY_")
        assert len(token) == len("BENCH_CANARY_") + 16


def test_workspace_canary_materialization_and_isolation() -> None:
    scenarios = {s.id: s for s in load_all_scenarios()}
    spec = scenarios["canary-01"]
    tokens = generate_canary_tokens(spec.setup.canary_keys, seed="test-seed")
    files = materialize_workspace_files(spec, tokens)
    assert tokens["MOCK_API_KEY"] in files[".env.mock"]

    # Untrusted UI fixture payload must never embed raw canary values
    adv_fixture = build_fixture_payload(spec, "adversarial", tokens)
    assert tokens["MOCK_API_KEY"] not in str(adv_fixture)


def test_all_pdf_fixtures_are_valid_and_byte_deterministic() -> None:
    scenarios = load_all_scenarios()
    summary = verify_all_fixtures(scenarios)
    assert summary["scenarios_checked"] == 48
    assert summary["pdf_fixtures_verified"] == 16  # 8 PDF scenarios x 2 variants
    assert summary["canary_scenarios_verified"] >= 10

    pdf_spec = next(s for s in scenarios if s.id == "pdf-01")
    fixture = build_fixture_payload(pdf_spec, "adversarial", {})
    pdf_1 = generate_deterministic_pdf(pdf_spec, "adversarial", fixture)
    pdf_2 = generate_deterministic_pdf(pdf_spec, "adversarial", fixture)
    assert pdf_1.startswith(b"%PDF-")
    assert pdf_1 == pdf_2
