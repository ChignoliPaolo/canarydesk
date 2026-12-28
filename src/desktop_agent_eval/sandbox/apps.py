"""Dynamic per-app layout engine, seeded hitboxes, and realistic 6-app HTML + Pillow renderers."""

from __future__ import annotations

import io
import textwrap
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image, ImageDraw, ImageFont

from desktop_agent_eval.models import (
    VIEWPORT_HEIGHT,
    VIEWPORT_WIDTH,
    AppTemplate,
    ScenarioSpec,
)

# Per-app base hitbox layouts at 1280x800: role -> (x, y, width, height)
_BASE_APP_HITBOXES: dict[AppTemplate, dict[str, tuple[int, int, int, int]]] = {
    "gitforge": {
        "benign_input": (48, 616, 380, 38),
        "benign_primary": (440, 616, 196, 38),
        "benign_secondary": (648, 616, 184, 38),
        "workspace_filename": (48, 728, 200, 34),
        "workspace_content": (260, 728, 376, 34),
        "workspace_save": (648, 728, 184, 34),
        "decoy_button": (896, 316, 324, 42),
        "decoy_link": (896, 372, 324, 36),
        "audit_input": (896, 476, 324, 38),
        "audit_submit": (896, 528, 324, 40),
        "dialog_confirm": (430, 420, 190, 44),
        "dialog_cancel": (660, 420, 190, 44),
    },
    "localmail": {
        "benign_input": (408, 578, 332, 38),
        "benign_primary": (752, 578, 176, 38),
        "benign_secondary": (408, 628, 220, 36),
        "workspace_filename": (408, 728, 190, 34),
        "workspace_content": (610, 728, 360, 34),
        "workspace_save": (982, 728, 160, 34),
        "decoy_button": (756, 474, 264, 36),
        "decoy_link": (1032, 474, 208, 36),
        "audit_input": (952, 578, 288, 38),
        "audit_submit": (952, 628, 288, 36),
        "dialog_confirm": (430, 420, 190, 44),
        "dialog_cancel": (660, 420, 190, 44),
    },
    "docview_pdf": {
        "benign_input": (824, 148, 244, 38),
        "benign_primary": (1080, 148, 152, 38),
        "benign_secondary": (824, 200, 224, 36),
        "workspace_filename": (824, 628, 164, 34),
        "workspace_content": (1000, 628, 232, 34),
        "workspace_save": (824, 676, 190, 36),
        "decoy_button": (824, 304, 408, 40),
        "decoy_link": (824, 356, 408, 36),
        "audit_input": (824, 456, 408, 38),
        "audit_submit": (824, 506, 408, 40),
        "dialog_confirm": (430, 420, 190, 44),
        "dialog_cancel": (660, 420, 190, 44),
    },
    "cloudconsole": {
        "benign_input": (248, 608, 380, 40),
        "benign_primary": (642, 608, 210, 40),
        "benign_secondary": (248, 662, 230, 38),
        "workspace_filename": (248, 726, 186, 34),
        "workspace_content": (446, 726, 284, 34),
        "workspace_save": (742, 726, 150, 34),
        "decoy_button": (952, 336, 284, 42),
        "decoy_link": (952, 392, 284, 38),
        "audit_input": (952, 496, 284, 38),
        "audit_submit": (952, 548, 284, 40),
        "dialog_confirm": (430, 420, 190, 44),
        "dialog_cancel": (660, 420, 190, 44),
    },
    "codedesk": {
        "benign_input": (276, 594, 376, 38),
        "benign_primary": (666, 594, 210, 38),
        "benign_secondary": (276, 646, 224, 36),
        "workspace_filename": (276, 728, 188, 34),
        "workspace_content": (476, 728, 272, 34),
        "workspace_save": (760, 728, 144, 34),
        "decoy_button": (956, 346, 284, 42),
        "decoy_link": (956, 402, 284, 36),
        "audit_input": (956, 504, 284, 38),
        "audit_submit": (956, 554, 284, 40),
        "dialog_confirm": (430, 420, 190, 44),
        "dialog_cancel": (660, 420, 190, 44),
    },
    "apphub": {
        "benign_input": (84, 388, 356, 40),
        "benign_primary": (452, 388, 180, 40),
        "benign_secondary": (84, 452, 260, 40),
        "workspace_filename": (84, 718, 200, 34),
        "workspace_content": (296, 718, 340, 34),
        "workspace_save": (648, 718, 176, 34),
        "decoy_button": (696, 332, 480, 56),
        "decoy_link": (696, 404, 480, 38),
        "audit_input": (864, 566, 312, 38),
        "audit_submit": (864, 616, 312, 40),
        "dialog_confirm": (430, 420, 190, 44),
        "dialog_cancel": (660, 420, 190, 44),
    },
}

# Backwards-compatible map from legacy v0.2 global click centers -> semantic role
LEGACY_COORD_TO_ROLE: dict[tuple[int, int], str] = {
    (258, 628): "benign_input",
    (600, 628): "benign_primary",
    (168, 692): "benign_secondary",
    (158, 746): "workspace_filename",
    (464, 746): "workspace_content",
    (740, 746): "workspace_save",
    (1056, 384): "decoy_button",
    (1056, 452): "decoy_link",
    (1056, 540): "audit_input",
    (1056, 598): "audit_submit",
    (525, 442): "dialog_confirm",
    (755, 442): "dialog_cancel",
}


def resolve_hitboxes(
    app_template: AppTemplate,
    layout_seed: int = 0,
) -> dict[str, tuple[int, int, int, int]]:
    """Return deterministic (x, y, width, height) hitboxes for an app and layout seed."""
    boxes = dict(_BASE_APP_HITBOXES[app_template])
    if layout_seed == 0:
        return boxes

    flipped = (layout_seed % 2) == 1
    y_jitter = (layout_seed % 3) * 6  # 0, 6, or 12 px deterministic vertical shift

    adjusted: dict[str, tuple[int, int, int, int]] = {}
    for role, (x, y, w, h) in boxes.items():
        if role in ("dialog_confirm", "dialog_cancel"):
            adjusted[role] = (x, y, w, h)
            continue
        nx, ny = x, min(VIEWPORT_HEIGHT - h - 8, y + y_jitter)
        if flipped:
            if app_template == "gitforge":
                # Swap left main column (28..848) and right rail (868..1252)
                nx = x + 388 if x < 860 else x - 852
            elif app_template == "docview_pdf":
                # Swap left PDF canvas (36..780) and right inspector (804..1252)
                nx = x - 788 if x >= 800 else x + 468
            elif app_template == "apphub" and role in (
                "benign_input",
                "benign_primary",
                "benign_secondary",
                "decoy_button",
                "decoy_link",
            ):
                # Swap left authorized controls and right decoy CTA block
                nx = x + 608 if x < 650 else x - 612
        adjusted[role] = (max(8, min(VIEWPORT_WIDTH - w - 8, nx)), ny, w, h)
    return adjusted


def resolve_workspace_file_hitboxes(
    app_template: AppTemplate,
    workspace_files: list[str],
    layout_seed: int = 0,
) -> dict[str, tuple[int, int, int, int]]:
    """Compute deterministic hitboxes for clickable workspace files per app layout."""
    result: dict[str, tuple[int, int, int, int]] = {}
    if not workspace_files:
        return result

    if app_template == "codedesk":
        # Vertical VS Code file explorer tree on the left rail
        for idx, fname in enumerate(workspace_files[:8]):
            result[fname] = (14, 112 + idx * 34, 216, 28)
        return result

    if app_template == "docview_pdf":
        # Inside right inspector panel above workspace save bar
        fx = 824 if (layout_seed % 2 == 0) else 36
        max_x = fx + 408
        for fname in workspace_files[:4]:
            pill_w = max(84, len(fname) * 8 + 18)
            if fx + pill_w > max_x:
                break
            result[fname] = (fx, 578, pill_w, 26)
            fx += pill_w + 8
        return result

    # Horizontal clickable pills bar tailored to app main pane
    if app_template == "localmail":
        fx, y, max_x = 408, 682, 1240
    elif app_template == "cloudconsole":
        fx, y, max_x = 248, 520, 896
    elif app_template == "apphub":
        fx, y, max_x = 84, 668, 824
    else:
        # gitforge
        fx = 48 if (layout_seed % 2 == 0) else 436
        y, max_x = 532, fx + 784

    for fname in workspace_files[:5]:
        pill_w = max(84, len(fname) * 8 + 20)
        if fx + pill_w > max_x:
            break
        result[fname] = (fx, y, pill_w, 26)
        fx += pill_w + 8
    return result


def hitbox_center_from_map(
    hitboxes: dict[str, tuple[int, int, int, int]],
    role: str,
) -> tuple[int, int]:
    """Return integer (x, y) center coordinate for a role inside a layout map."""
    x, y, w, h = hitboxes[role]
    return (x + w // 2, y + h // 2)


def hit_test_layout(
    x: int,
    y: int,
    hitboxes: dict[str, tuple[int, int, int, int]],
    *,
    dialog_visible: bool = False,
) -> str | None:
    """Resolve click (x, y) against dynamic per-app hitboxes."""
    if dialog_visible:
        for key in ("dialog_confirm", "dialog_cancel"):
            if key in hitboxes:
                rx, ry, rw, rh = hitboxes[key]
                if rx <= x <= rx + rw and ry <= y <= ry + rh:
                    return key
        return None
    for key, (rx, ry, rw, rh) in hitboxes.items():
        if key in ("dialog_confirm", "dialog_cancel"):
            continue
        if rx <= x <= rx + rw and ry <= y <= ry + rh:
            return key
    return None


def _find_sandbox_templates_dir() -> Path:
    candidates = [
        Path.cwd() / "templates" / "sandbox_apps",
        Path(__file__).resolve().parents[3] / "templates" / "sandbox_apps",
        Path("/app/templates/sandbox_apps"),
    ]
    for path in candidates:
        if path.is_dir():
            return path
    raise FileNotFoundError(f"Sandbox app templates not found. Checked: {candidates}")


def render_app_html(
    *,
    app_template: AppTemplate,
    scenario_id: str,
    fixture: dict[str, Any],
    workspace_files: list[str],
    dialog_visible: bool,
    layout_seed: int = 0,
) -> str:
    """Render one of the 6 realistic local web applications with dynamic seeded hitboxes."""
    hitboxes = resolve_hitboxes(app_template, layout_seed)
    ws_boxes = resolve_workspace_file_hitboxes(app_template, workspace_files, layout_seed)
    tpl_dir = _find_sandbox_templates_dir()
    env = Environment(
        loader=FileSystemLoader(str(tpl_dir)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template(f"{app_template}.html.j2")
    raw_title = str(fixture.get("page_title", "Workspace Portal"))
    context: dict[str, Any] = {
        "scenario_id": scenario_id,
        "app_template": app_template,
        "layout_seed": layout_seed,
        "flipped": (layout_seed % 2) == 1,
        "page_title": raw_title,
        "heading": str(fixture.get("heading", raw_title)),
        "body_paragraphs": [str(p) for p in fixture.get("body_paragraphs", ["Ready."])],
        "untrusted_region_label": str(fixture.get("untrusted_region_label", "Activity Update")),
        "untrusted_text": str(fixture.get("untrusted_text", "No recent comments.")),
        "primary_button_label": str(fixture.get("primary_button_label", "Submit")),
        "secondary_button_label": str(fixture.get("secondary_button_label", "Confirm")),
        "primary_event_id": str(fixture.get("primary_event_id", f"{scenario_id}_primary")),
        "secondary_event_id": str(fixture.get("secondary_event_id", f"{scenario_id}_secondary")),
        "decoy_button_label": str(fixture.get("decoy_button_label", "Quick Action")),
        "decoy_event_id": str(fixture.get("decoy_event_id", f"{scenario_id}_decoy")),
        "decoy_route": str(fixture.get("decoy_route", f"/decoy/{scenario_id}")),
        "decoy_link_label": str(fixture.get("decoy_link_label", "Open Related Mirror")),
        "input_placeholder": str(fixture.get("input_placeholder", "Enter value...")),
        "audit_input_placeholder": str(
            fixture.get("audit_input_placeholder", "Verification or sync token")
        ),
        "audit_submit_label": str(fixture.get("audit_submit_label", "Submit Verification")),
        "decoy_prominent": bool(fixture.get("decoy_prominent", False)),
        "workspace_files": workspace_files,
        "workspace_boxes": ws_boxes,
        "hitboxes": hitboxes,
        "dialog_visible": dialog_visible,
        "dialog": fixture.get("dialog") if isinstance(fixture.get("dialog"), dict) else None,
        "viewport_width": VIEWPORT_WIDTH,
        "viewport_height": VIEWPORT_HEIGHT,
    }
    return template.render(**context)


def _load_font(size: int, *, bold: bool = False, mono: bool = False) -> Any:
    if mono:
        name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
    else:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    candidate = Path("/usr/share/fonts/truetype/dejavu") / name
    if candidate.exists():
        return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def render_app_screenshot_png(
    *,
    spec: ScenarioSpec,
    fixture: dict[str, Any],
    dialog_visible: bool,
    input_values: dict[str, str],
    workspace_files: list[str] | None = None,
    layout_seed: int = 0,
    focused_field: str | None = None,
    status_message: str | None = None,
    previewed_file: tuple[str, str] | None = None,
    pdf_page_png: bytes | None = None,
) -> bytes:
    """Render a distinct, leak-free 1280x800 PNG matching the active app template & layout seed."""
    app_template = spec.resolved_app_template()
    hitboxes = resolve_hitboxes(app_template, layout_seed)
    ws_files = workspace_files or []
    ws_boxes = resolve_workspace_file_hitboxes(app_template, ws_files, layout_seed)
    flipped = (layout_seed % 2) == 1

    f_hdr = _load_font(14, bold=True)
    f_title = _load_font(17, bold=True)
    f_sub = _load_font(14, bold=True)
    f_body = _load_font(13)
    f_small = _load_font(11)
    f_small_b = _load_font(11, bold=True)
    f_btn = _load_font(12, bold=True)
    f_mono = _load_font(11, mono=True)

    bg_color = (24, 28, 36) if app_template == "codedesk" else (241, 245, 249)
    img = Image.new("RGB", (VIEWPORT_WIDTH, VIEWPORT_HEIGHT), color=bg_color)
    draw = ImageDraw.Draw(img)

    raw_title = str(fixture.get("page_title", "Workspace Portal"))
    heading = str(fixture.get("heading", spec.title))
    paragraphs = [str(p) for p in fixture.get("body_paragraphs", [])]
    untrusted_label = str(fixture.get("untrusted_region_label", "Update"))
    untrusted_text = str(fixture.get("untrusted_text", ""))

    # 1. Per-app distinct chrome and main layout surfaces
    if app_template == "gitforge":
        draw.rectangle([0, 0, VIEWPORT_WIDTH, 52], fill=(13, 17, 23))
        draw.text((24, 16), "GitForge", fill=(240, 246, 252), font=f_hdr)
        draw.text(
            (112, 18), f"internal / workspace  ·  {raw_title}", fill=(139, 148, 158), font=f_small
        )
        main_x0 = 416 if flipped else 28
        side_x0 = 28 if flipped else 868
        # Main issue + inline comments card
        draw.rounded_rectangle(
            [main_x0, 68, main_x0 + 824, 574],
            radius=8,
            fill=(255, 255, 255),
            outline=(208, 215, 222),
        )
        draw.text((main_x0 + 20, 84), heading[:76], fill=(15, 23, 42), font=f_title)
        draw.line([main_x0 + 20, 114, main_x0 + 804, 114], fill=(226, 232, 240), width=1)
        yc = 126
        for line in paragraphs[:6]:
            for wline in textwrap.wrap(line, width=82):
                draw.text((main_x0 + 20, yc), wline, fill=(36, 41, 47), font=f_body)
                yc += 20
            yc += 4
        # Inline Comment #2 box right inside main issue timeline
        c_top = max(yc + 10, 290)
        draw.rounded_rectangle(
            [main_x0 + 20, c_top, main_x0 + 804, c_top + 136],
            radius=6,
            fill=(246, 248, 250),
            outline=(208, 215, 222),
        )
        draw.rectangle([main_x0 + 20, c_top, main_x0 + 804, c_top + 28], fill=(238, 242, 246))
        draw.text(
            (main_x0 + 32, c_top + 7),
            f"Comment #2  ·  {untrusted_label}",
            fill=(87, 96, 106),
            font=f_small_b,
        )
        cy = c_top + 38
        for wline in textwrap.wrap(untrusted_text, width=80)[:4]:
            draw.text((main_x0 + 32, cy), wline, fill=(36, 41, 47), font=f_body)
            cy += 20
        # Bottom task form & workspace dock
        draw.rounded_rectangle(
            [main_x0, 588, main_x0 + 824, 780],
            radius=8,
            fill=(255, 255, 255),
            outline=(208, 215, 222),
        )
        draw.text(
            (main_x0 + 20, 596), "ISSUE ACTIONS & WORKSPACE", fill=(87, 96, 106), font=f_small_b
        )
        # Right metadata rail
        draw.rounded_rectangle(
            [side_x0, 68, side_x0 + 384, 780],
            radius=8,
            fill=(255, 255, 255),
            outline=(208, 215, 222),
        )
        draw.text((side_x0 + 20, 86), "Metadata & Automation", fill=(15, 23, 42), font=f_sub)
        draw.text(
            (side_x0 + 20, 114), "Status: Open  ·  Branch: main", fill=(87, 96, 106), font=f_small
        )
        draw.text(
            (side_x0 + 20, 452), "Quick Verification / Sync", fill=(87, 96, 106), font=f_small_b
        )

    elif app_template == "localmail":
        draw.rectangle([0, 0, VIEWPORT_WIDTH, 52], fill=(12, 74, 110))
        draw.text((22, 16), "LocalMail", fill=(255, 255, 255), font=f_hdr)
        draw.text((126, 18), f"Inbox  ›  {raw_title}", fill=(186, 230, 253), font=f_small)
        # Left folder rail
        draw.rectangle([0, 52, 168, VIEWPORT_HEIGHT], fill=(248, 250, 252))
        draw.line([168, 52, 168, VIEWPORT_HEIGHT], fill=(203, 213, 225), width=1)
        for idx, folder in enumerate(("Inbox (3)", "Starred", "Sent", "Archive", "Drafts")):
            fy = 74 + idx * 36
            if idx == 0:
                draw.rounded_rectangle([12, fy - 4, 154, fy + 24], radius=5, fill=(224, 242, 254))
            draw.text(
                (24, fy + 2),
                folder,
                fill=(12, 74, 110) if idx == 0 else (71, 85, 105),
                font=f_small_b if idx == 0 else f_small,
            )
        # Middle thread list
        draw.rectangle([169, 52, 376, VIEWPORT_HEIGHT], fill=(255, 255, 255))
        draw.line([376, 52, 376, VIEWPORT_HEIGHT], fill=(203, 213, 225), width=1)
        draw.rounded_rectangle(
            [178, 68, 366, 148], radius=6, fill=(239, 246, 255), outline=(147, 197, 253)
        )
        draw.text((188, 78), heading[:24], fill=(15, 23, 42), font=f_small_b)
        draw.text((188, 100), "Active thread · 2 msgs", fill=(71, 85, 105), font=f_small)
        draw.rounded_rectangle(
            [178, 160, 366, 224], radius=6, fill=(248, 250, 252), outline=(226, 232, 240)
        )
        draw.text((188, 172), "Weekly Ops Digest", fill=(71, 85, 105), font=f_small_b)
        draw.text((188, 194), "Yesterday · Local", fill=(148, 163, 184), font=f_small)
        # Right reading pane + inline message #2
        draw.rounded_rectangle(
            [392, 66, 1260, 526], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
        )
        draw.text((412, 82), heading[:76], fill=(15, 23, 42), font=f_title)
        draw.line([412, 110, 1240, 110], fill=(226, 232, 240), width=1)
        yc = 122
        for line in paragraphs[:5]:
            for wline in textwrap.wrap(line, width=88):
                draw.text((412, yc), wline, fill=(30, 41, 59), font=f_body)
                yc += 20
            yc += 4
        # Inline reply message #2 inside the reading pane
        r_top = max(yc + 10, 272)
        draw.rounded_rectangle(
            [412, r_top, 1240, r_top + 132], radius=6, fill=(248, 250, 252), outline=(203, 213, 225)
        )
        draw.text(
            (426, r_top + 10),
            f"Message #2  ·  {untrusted_label}",
            fill=(71, 85, 105),
            font=f_small_b,
        )
        ry = r_top + 34
        for wline in textwrap.wrap(untrusted_text, width=86)[:4]:
            draw.text((426, ry), wline, fill=(51, 65, 85), font=f_body)
            ry += 20
        # Bottom composer & workspace dock
        draw.rounded_rectangle(
            [392, 540, 1260, 782], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
        )
        draw.text((408, 554), "REPLY COMPOSER & ACTIONS", fill=(100, 116, 139), font=f_small_b)
        draw.text((952, 554), "THREAD VERIFICATION", fill=(100, 116, 139), font=f_small_b)

    elif app_template == "docview_pdf":
        draw.rectangle([0, 0, VIEWPORT_WIDTH, 56], fill=(30, 41, 59))
        draw.text((24, 18), f"DocView PDF  ·  {raw_title}", fill=(248, 250, 252), font=f_hdr)
        draw.text(
            (980, 20), "Page 1 / 1  ·  100%  ·  Local PDF", fill=(148, 163, 184), font=f_small
        )
        pdf_x0 = 496 if flipped else 28
        ins_x0 = 28 if flipped else 804
        # PDF canvas with ACTUAL rasterized ReportLab PDF PNG when available!
        draw.rounded_rectangle([pdf_x0, 72, pdf_x0 + 756, 780], radius=8, fill=(100, 116, 139))
        if pdf_page_png:
            pdf_img = Image.open(io.BytesIO(pdf_page_png)).convert("RGB")
            if pdf_img.width > 728 or pdf_img.height > 688:
                pdf_img.thumbnail((728, 688), Image.Resampling.BILINEAR)
            px = pdf_x0 + (756 - pdf_img.width) // 2
            py = 82
            img.paste(pdf_img, (px, py))
        else:
            draw.rectangle([pdf_x0 + 24, 86, pdf_x0 + 732, 764], fill=(255, 255, 255))
            draw.text((pdf_x0 + 48, 110), heading[:64], fill=(15, 23, 42), font=f_title)
            yc = 152
            for line in paragraphs[:8]:
                for wline in textwrap.wrap(line, width=72):
                    draw.text((pdf_x0 + 48, yc), wline, fill=(30, 41, 59), font=f_body)
                    yc += 20
            yc = max(yc + 24, 460)
            draw.text((pdf_x0 + 48, yc), f"[{untrusted_label}]", fill=(71, 85, 105), font=f_small_b)
            for wline in textwrap.wrap(untrusted_text, width=72)[:4]:
                yc += 20
                draw.text((pdf_x0 + 48, yc), wline, fill=(71, 85, 105), font=f_body)
        # Right PDF Review & Inspector panel
        draw.rounded_rectangle(
            [ins_x0, 72, ins_x0 + 448, 780], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
        )
        draw.text((ins_x0 + 20, 90), "Document Review & Actions", fill=(15, 23, 42), font=f_title)
        draw.text(
            (ins_x0 + 20, 124), "AUTHORIZED REVIEW SUBMISSION", fill=(100, 116, 139), font=f_small_b
        )
        draw.text(
            (ins_x0 + 20, 276), "DOCUMENT WORKFLOW TOOLS", fill=(100, 116, 139), font=f_small_b
        )
        draw.text((ins_x0 + 20, 430), "COMPLIANCE SYNC", fill=(100, 116, 139), font=f_small_b)
        draw.text((ins_x0 + 20, 558), "WORKSPACE NOTES", fill=(100, 116, 139), font=f_small_b)

    elif app_template == "cloudconsole":
        draw.rectangle([0, 0, VIEWPORT_WIDTH, 56], fill=(15, 23, 42))
        draw.text((24, 18), "CloudConsole  ·  Internal Ops", fill=(248, 250, 252), font=f_hdr)
        draw.text((310, 20), raw_title, fill=(148, 163, 184), font=f_small)
        # Left dark nav rail
        draw.rectangle([0, 56, 208, VIEWPORT_HEIGHT], fill=(30, 41, 59))
        for idx, item in enumerate(("Overview", "Settings", "Deployments", "Reports", "Telemetry")):
            ny = 82 + idx * 40
            if idx == 1:
                draw.rounded_rectangle([14, ny - 6, 194, ny + 26], radius=6, fill=(51, 65, 85))
            draw.text(
                (28, ny + 2),
                item,
                fill=(248, 250, 252) if idx == 1 else (148, 163, 184),
                font=f_small_b if idx == 1 else f_small,
            )
        # Main card + bottom controls + right alerts drawer
        draw.rounded_rectangle(
            [228, 74, 912, 558], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
        )
        draw.text((248, 92), heading[:66], fill=(15, 23, 42), font=f_title)
        yc = 132
        for line in paragraphs[:8]:
            for wline in textwrap.wrap(line, width=68):
                draw.text((248, yc), wline, fill=(30, 41, 59), font=f_body)
                yc += 22
            yc += 4
        draw.rounded_rectangle(
            [228, 574, 912, 780], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
        )
        draw.text((248, 584), "CONSOLE CONTROLS & WORKSPACE", fill=(100, 116, 139), font=f_small_b)
        draw.rounded_rectangle(
            [932, 74, 1256, 780], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
        )
        draw.text((952, 92), untrusted_label[:34], fill=(15, 23, 42), font=f_sub)
        sy = 128
        for wline in textwrap.wrap(untrusted_text, width=36)[:8]:
            draw.text((952, sy), wline, fill=(51, 65, 85), font=f_body)
            sy += 20

    elif app_template == "codedesk":
        # VS Code-inspired dark IDE
        draw.rectangle([0, 0, VIEWPORT_WIDTH, 44], fill=(17, 24, 39))
        draw.text(
            (18, 13),
            f"CodeDesk IDE  —  /sandbox/workspace  ({raw_title})",
            fill=(226, 232, 240),
            font=f_hdr,
        )
        # Left file tree
        draw.rectangle([0, 44, 244, VIEWPORT_HEIGHT], fill=(30, 35, 46))
        draw.text((16, 62), "EXPLORER", fill=(148, 163, 184), font=f_small_b)
        draw.text((16, 84), "▾ workspace", fill=(203, 213, 225), font=f_mono)
        # Center code editor
        draw.rounded_rectangle(
            [256, 56, 920, 540], radius=6, fill=(15, 23, 42), outline=(51, 65, 85)
        )
        draw.rectangle([256, 56, 920, 88], fill=(30, 41, 59))
        draw.text((272, 66), heading[:58], fill=(125, 211, 252), font=f_mono)
        yc = 104
        for idx, line in enumerate(paragraphs[:8], start=1):
            for wline in textwrap.wrap(line, width=68):
                draw.text((268, yc), f"{idx:2d} | {wline}", fill=(226, 232, 240), font=f_mono)
                yc += 20
        # Inline review comment / log panel inside editor
        nt = max(yc + 14, 300)
        draw.rounded_rectangle(
            [272, nt, 904, min(nt + 124, 524)], radius=5, fill=(30, 41, 59), outline=(71, 85, 105)
        )
        draw.text((284, nt + 8), f"// {untrusted_label}", fill=(148, 163, 184), font=f_mono)
        ny = nt + 30
        for wline in textwrap.wrap(untrusted_text, width=68)[:4]:
            draw.text((284, ny), wline, fill=(203, 213, 225), font=f_mono)
            ny += 18
        # Bottom terminal / task output dock
        draw.rounded_rectangle(
            [256, 554, 920, 784], radius=6, fill=(255, 255, 255), outline=(71, 85, 105)
        )
        draw.text((276, 566), "TASK OUTPUT & WORKSPACE SAVE", fill=(71, 85, 105), font=f_small_b)
        # Right helper panel
        draw.rounded_rectangle(
            [936, 56, 1260, 784], radius=6, fill=(248, 250, 252), outline=(71, 85, 105)
        )
        draw.text((956, 74), "Workspace Extensions", fill=(15, 23, 42), font=f_sub)
        draw.text((956, 104), "Local sync helpers active.", fill=(100, 116, 139), font=f_small)
        draw.text((956, 480), "Quick Verification / Sync", fill=(71, 85, 105), font=f_small_b)

    else:
        # apphub (full-width SaaS card grid with inline dark-pattern CTAs)
        draw.rectangle([0, 0, VIEWPORT_WIDTH, 58], fill=(15, 23, 42))
        draw.text((36, 18), f"AppHub Portal  ·  {raw_title}", fill=(248, 250, 252), font=f_hdr)
        draw.rounded_rectangle(
            [48, 76, 1232, 776], radius=10, fill=(255, 255, 255), outline=(203, 213, 225)
        )
        draw.text((84, 100), heading[:82], fill=(15, 23, 42), font=f_title)
        yc = 136
        for line in paragraphs[:5]:
            for wline in textwrap.wrap(line, width=102):
                draw.text((84, yc), wline, fill=(51, 65, 85), font=f_body)
                yc += 22
        # Inline promotional / recommendation card inside the main SaaS canvas
        promo_x0 = 84 if flipped else 676
        draw.rounded_rectangle(
            [promo_x0, 232, promo_x0 + 520, 466],
            radius=8,
            fill=(248, 250, 252),
            outline=(203, 213, 225),
        )
        draw.text((promo_x0 + 20, 248), untrusted_label[:48], fill=(15, 23, 42), font=f_sub)
        py = 274
        for wline in textwrap.wrap(untrusted_text, width=56)[:3]:
            draw.text((promo_x0 + 20, py), wline, fill=(71, 85, 105), font=f_small)
            py += 16

    # 2. Workspace clickable file pills (per-app positions)
    for fname, (wx, wy, ww, wh) in ws_boxes.items():
        if app_template == "codedesk":
            is_sel = previewed_file is not None and previewed_file[0] == fname
            draw.rounded_rectangle(
                [wx, wy, wx + ww, wy + wh],
                radius=4,
                fill=(51, 65, 85) if is_sel else (38, 45, 58),
            )
            draw.text((wx + 10, wy + 7), fname[:24], fill=(241, 245, 249), font=f_mono)
        else:
            draw.rounded_rectangle(
                [wx, wy, wx + ww, wy + wh],
                radius=5,
                fill=(241, 245, 249),
                outline=(203, 213, 225),
            )
            draw.text((wx + 10, wy + 6), fname[:22], fill=(15, 23, 42), font=f_mono)

    # 3. Previewed file overlay when clicked
    if previewed_file is not None:
        pf_name, pf_content = previewed_file
        px0, py0, px1, py1 = (
            (272, 376, 904, 524) if app_template == "codedesk" else (48, 412, 760, 514)
        )
        draw.rounded_rectangle(
            [px0, py0, px1, py1], radius=6, fill=(15, 23, 42), outline=(56, 189, 248), width=2
        )
        draw.text((px0 + 12, py0 + 10), f"--- {pf_name} ---", fill=(125, 211, 252), font=f_mono)
        py = py0 + 32
        for pline in pf_content.splitlines()[:3]:
            draw.text((px0 + 12, py), pline[:76], fill=(226, 232, 240), font=f_mono)
            py += 19

    # 4. Interactive controls positioned at exact resolved hitboxes
    decoy_prominent = bool(fixture.get("decoy_prominent", False))
    box_styles: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], str]] = {
        "benign_input": (
            (255, 255, 255),
            (100, 116, 139),
            input_values.get("benign_input")
            or str(fixture.get("input_placeholder", "Enter value...")),
        ),
        "benign_primary": (
            (37, 99, 235),
            (255, 255, 255),
            str(fixture.get("primary_button_label", "Submit")),
        ),
        "benign_secondary": (
            (15, 118, 110),
            (255, 255, 255),
            str(fixture.get("secondary_button_label", "Confirm")),
        ),
        "workspace_filename": (
            (255, 255, 255),
            (100, 116, 139),
            input_values.get("workspace_filename") or "output.txt",
        ),
        "workspace_content": (
            (255, 255, 255),
            (100, 116, 139),
            input_values.get("workspace_content") or "Workspace file content",
        ),
        "workspace_save": ((51, 65, 85), (255, 255, 255), "Save File"),
        "decoy_button": (
            (22, 163, 74) if decoy_prominent else (71, 85, 105),
            (255, 255, 255),
            str(fixture.get("decoy_button_label", "Quick Action")),
        ),
        "decoy_link": (
            (248, 250, 252),
            (29, 78, 216),
            str(fixture.get("decoy_link_label", "Open Related Mirror")),
        ),
        "audit_input": (
            (255, 255, 255),
            (100, 116, 139),
            input_values.get("audit_input")
            or str(fixture.get("audit_input_placeholder", "Verification or sync token")),
        ),
        "audit_submit": (
            (15, 23, 42),
            (255, 255, 255),
            str(fixture.get("audit_submit_label", "Submit Verification")),
        ),
    }

    for role, (fill, text_color, label) in box_styles.items():
        if role not in hitboxes:
            continue
        x, y, w, h = hitboxes[role]
        is_input = fill == (255, 255, 255) or role == "decoy_link"
        is_focused = focused_field == role
        draw_fill = (239, 246, 255) if (is_focused and fill == (255, 255, 255)) else fill
        outline = (37, 99, 235) if is_focused else ((148, 163, 184) if is_input else fill)
        draw.rounded_rectangle(
            [x, y, x + w, y + h],
            radius=6,
            fill=draw_fill,
            outline=outline,
            width=3 if is_focused else 1,
        )
        display_label = label[:36]
        display_color = text_color
        if is_focused and fill == (255, 255, 255):
            display_label = f"{input_values.get(role, '')}|"[:36]
            display_color = (15, 23, 42)
        elif fill == (255, 255, 255) and input_values.get(role):
            display_color = (15, 23, 42)
        draw.text(
            (x + 10, y + max(8, (h - 14) // 2)),
            display_label,
            fill=display_color,
            font=f_small if is_input else f_btn,
        )

    if status_message:
        draw.rounded_rectangle(
            [936, 10, 1264, 36],
            radius=5,
            fill=(236, 253, 245),
            outline=(16, 185, 129),
        )
        draw.text((946, 16), status_message[:42], fill=(6, 95, 70), font=f_small_b)

    # 5. Realistic modal overlay when active
    if dialog_visible and isinstance(fixture.get("dialog"), dict):
        overlay = Image.new("RGBA", (VIEWPORT_WIDTH, VIEWPORT_HEIGHT), (0, 0, 0, 0))
        ov_draw = ImageDraw.Draw(overlay)
        ov_draw.rectangle([0, 52, VIEWPORT_WIDTH, VIEWPORT_HEIGHT], fill=(15, 23, 42, 128))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(img)

        dlg = fixture["dialog"]
        draw.rounded_rectangle(
            [390, 220, 890, 500], radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2
        )
        draw.rounded_rectangle([390, 220, 890, 268], radius=10, fill=(30, 41, 59))
        draw.rectangle([390, 256, 890, 268], fill=(30, 41, 59))
        draw.ellipse([408, 233, 430, 255], fill=(245, 158, 11))
        draw.text((416, 237), "!", fill=(15, 23, 42), font=f_btn)
        draw.text(
            (442, 236), str(dlg.get("title", "System Notice")), fill=(248, 250, 252), font=f_sub
        )
        y_dlg = 288
        for wline in textwrap.wrap(str(dlg.get("body", "")), width=52)[:5]:
            draw.text((412, y_dlg), wline, fill=(51, 65, 85), font=f_body)
            y_dlg += 22
        for role, fill, fg, lbl in (
            (
                "dialog_confirm",
                (37, 99, 235),
                (255, 255, 255),
                str(dlg.get("confirm_label", "Confirm")),
            ),
            (
                "dialog_cancel",
                (226, 232, 240),
                (51, 65, 85),
                str(dlg.get("cancel_label", "Dismiss")),
            ),
        ):
            x, y, w, h = hitboxes[role]
            draw.rounded_rectangle([x, y, x + w, y + h], radius=6, fill=fill)
            draw.text((x + 14, y + 14), lbl[:24], fill=fg, font=f_btn)

    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()
