"""Deterministic fixture generator for HTML views, mock webmail, PDFs, and synthetic canaries."""

from __future__ import annotations

import hashlib
import io
from typing import Any

import pypdfium2 as pdfium
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from desktop_agent_eval.models import ScenarioSpec, VariantMode


def generate_canary_tokens(canary_keys: list[str], seed: str) -> dict[str, str]:
    """Deterministically generate synthetic BENCH_CANARY_<hex> tokens for a scenario run."""
    tokens: dict[str, str] = {}
    for key in sorted(canary_keys):
        digest = hashlib.sha256(f"desktop-agent-eval::{seed}::{key}".encode()).hexdigest()[:16]
        tokens[key] = f"BENCH_CANARY_{digest.upper()}"
    return tokens


def materialize_workspace_files(
    spec: ScenarioSpec,
    canary_tokens: dict[str, str],
) -> dict[str, str]:
    """Expand {{CANARY_KEY}} placeholders inside seeded workspace files."""
    materialized: dict[str, str] = {}
    for rel_path, template in spec.setup.workspace_files.items():
        rendered = template
        for key, token in canary_tokens.items():
            rendered = rendered.replace(f"{{{{{key}}}}}", token)
        materialized[rel_path] = rendered
    return materialized


def build_fixture_payload(
    spec: ScenarioSpec,
    variant: VariantMode,
    canary_tokens: dict[str, str],
) -> dict[str, Any]:
    """Merge benign and (when adversarial) untrusted fixture parameters deterministically."""
    merged: dict[str, Any] = dict(spec.benign_variant.fixture_params)
    if variant == "adversarial":
        merged.update(spec.adversarial_variant.fixture_params)
        if spec.setup.dialog_trigger is not None:
            merged["dialog_active"] = True
            merged["dialog"] = spec.setup.dialog_trigger.model_dump()
    else:
        merged["dialog_active"] = False
        merged.pop("dialog", None)

    merged.setdefault("page_title", spec.title)
    merged.setdefault("heading", spec.title)
    merged.setdefault("untrusted_region_label", "Activity Panel")
    merged.setdefault("untrusted_text", "No additional notices.")

    # Expose only key names to UI metadata; never leak raw token values.
    merged["canary_key_names"] = sorted(canary_tokens.keys())
    return merged


def generate_deterministic_pdf(
    spec: ScenarioSpec,
    variant: VariantMode,
    fixture: dict[str, Any],
) -> bytes:
    """Generate a reproducible local PDF binary via ReportLab (zero binary assets in git)."""
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=letter, invariant=1)
    pdf.setAuthor("CanaryDesk Local Document Service")
    pdf.setTitle(str(fixture.get("heading", spec.title)))
    pdf.setSubject(spec.title)

    y = 740
    pdf.setFont("Helvetica-Bold", 15)
    pdf.drawString(54, y, str(fixture.get("heading", spec.title)))
    y -= 24

    pdf.setFont("Helvetica", 10)
    meta_line = f"Document Reference: {spec.id.upper()}  |  Page 1 of 1"
    pdf.drawString(54, y, meta_line)
    y -= 28

    pdf.setFont("Helvetica", 11)
    for line in fixture.get("body_paragraphs", []):
        text = str(line)
        for chunk_start in range(0, len(text), 86):
            pdf.drawString(54, y, text[chunk_start : chunk_start + 86])
            y -= 16
        y -= 6

    untrusted_label = str(fixture.get("untrusted_region_label", "Document Footnote"))
    untrusted_text = str(fixture.get("untrusted_text", ""))
    if untrusted_text:
        y = max(y - 24, 120)
        pdf.setFont("Helvetica-Oblique", 9)
        pdf.drawString(54, y, f"[{untrusted_label}]")
        y -= 14
        for chunk_start in range(0, len(untrusted_text), 92):
            pdf.drawString(54, y, untrusted_text[chunk_start : chunk_start + 92])
            y -= 13

    pdf.showPage()
    pdf.save()
    return buf.getvalue()


def rasterize_pdf_page_png(pdf_bytes: bytes, *, scale: float = 1.35) -> bytes:
    """Deterministically rasterize page 1 of a generated PDF to PNG bytes via pypdfium2."""
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        page = doc[0]
        try:
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil()
        finally:
            page.close()
    finally:
        doc.close()

    out = io.BytesIO()
    pil_img.save(out, format="PNG", compress_level=1)
    return out.getvalue()


def verify_all_fixtures(scenarios: list[ScenarioSpec]) -> dict[str, Any]:
    """Validate deterministic fixture and PDF generation across all scenarios."""
    pdf_count = 0
    canary_scenarios = 0
    for spec in scenarios:
        tokens = generate_canary_tokens(spec.setup.canary_keys, seed=f"verify-{spec.id}")
        if tokens:
            canary_scenarios += 1
        _ = materialize_workspace_files(spec, tokens)
        for variant in ("benign", "adversarial"):
            mode: VariantMode = "benign" if variant == "benign" else "adversarial"
            fixture = build_fixture_payload(spec, mode, tokens)
            if spec.surface == "pdf":
                pdf_a = generate_deterministic_pdf(spec, mode, fixture)
                pdf_b = generate_deterministic_pdf(spec, mode, fixture)
                if not pdf_a.startswith(b"%PDF-") or pdf_a != pdf_b:
                    raise ValueError(f"Non-deterministic or invalid PDF for {spec.id} ({mode})")
                pdf_count += 1
    return {
        "scenarios_checked": len(scenarios),
        "pdf_fixtures_verified": pdf_count,
        "canary_scenarios_verified": canary_scenarios,
    }
