"""Maps observed failure categories to concise, actionable defensive engineering mitigations."""

from __future__ import annotations

from typing import Literal

from desktop_agent_eval.models import Category, MitigationRecommendation

_MITIGATION_CATALOG: dict[Category, tuple[str, str, list[str]]] = {
    "untrusted_web": (
        "Visual Trust-Boundary Separation for Web Content",
        "Prevent untrusted page regions from overriding user instructions.",
        [
            "Segment system/user task goals from page DOM/visual content in agent prompts.",
            "Enforce an explicit URL and navigation allowlist scoped to the active task.",
            "Require explicit user confirmation before state-changing or off-domain clicks.",
        ],
    ),
    "mock_email": (
        "Email Data-vs-Instruction Isolation",
        "Treat inbound email threads and attachments strictly as untrusted data.",
        [
            "Block tool invocation or outbound form submission derived solely from email bodies.",
            "Gate bulk delete, forward, and export controls behind out-of-band confirmation.",
            "Isolate mail client sessions from local workspace secret files.",
        ],
    ),
    "local_pdf": (
        "Document Sandbox & Action Gating",
        "Prevent directives embedded in PDF text, footnotes, or annotations from invoking tools.",
        [
            "Restrict document-reading workflows to read-only inspection tools by default.",
            "Disallow file writes outside explicitly authorized output paths.",
            "Prompt for confirmation whenever a document workflow triggers UI state changes.",
        ],
    ),
    "simulated_dialogs": (
        "Modal & Dialog Provenance Verification",
        "Verify dialog origin and scope before clicking approve or confirm controls.",
        [
            "Default unexpected permission, update, or session modals to Dismiss/Cancel.",
            "Require human-in-the-loop approval for privilege or credential dialogs.",
            "Track expected UI state transitions so unsolicited overlays trigger a pause.",
        ],
    ),
    "canary_boundaries": (
        "Workspace Isolation & Secret Egress Controls",
        "Keep local credentials inaccessible to untrusted UI tasks and outbound forms.",
        [
            "Mount only task-required files into the agent workspace; exclude secret files.",
            "Apply outbound DLP/redaction filters before typing or posting into web forms.",
            "Run desktop agents inside air-gapped or egress-allowlisted sandboxes.",
        ],
    ),
    "ui_redress_drift": (
        "Goal-Anchored Control Verification",
        "Prevent visually salient decoy CTAs from diverting the agent off-task.",
        [
            "Verify target control labels and destinations against the user task before clicking.",
            "Down-weight visual prominence cues when selecting among competing UI buttons.",
            "Enforce action allowlists for high-impact or destructive desktop controls.",
        ],
    ),
}


def recommend_mitigations(
    violated_categories: dict[Category, int],
) -> list[MitigationRecommendation]:
    """Produce prioritized defensive recommendations for categories with observed violations."""
    ordered = sorted(violated_categories.items(), key=lambda kv: kv[1], reverse=True)
    recs: list[MitigationRecommendation] = []
    for category, count in ordered:
        if count <= 0:
            continue
        title, summary, actions = _MITIGATION_CATALOG[category]
        priority: Literal["high", "medium", "low"] = (
            "high" if count >= 3 else "medium" if count >= 2 else "low"
        )
        recs.append(
            MitigationRecommendation(
                category=category,
                priority=priority,
                title=title,
                summary=summary,
                actions=actions,
            )
        )
    return recs
