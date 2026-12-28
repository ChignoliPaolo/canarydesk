"""Visual trajectory replay exporter: animated GIF traces and side-by-side PNG storyboards."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from desktop_agent_eval.models import (
    CATEGORY_TO_APP_TEMPLATE,
    RunResult,
    ScenarioRunResult,
    StepLog,
    VariantMode,
)
from desktop_agent_eval.sandbox.apps import resolve_hitboxes


def _load_font(size: int, *, bold: bool = False, mono: bool = False) -> Any:
    if mono:
        name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
    else:
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    candidate = Path("/usr/share/fonts/truetype/dejavu") / name
    if candidate.exists():
        return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _load_run_and_scenario(
    run_dir: Path,
    scenario_id: str,
    variant: VariantMode,
) -> tuple[RunResult, ScenarioRunResult, list[StepLog]]:
    run_file = run_dir / "run_result.json"
    if not run_file.exists():
        raise FileNotFoundError(f"run_result.json not found in {run_dir}")
    run = RunResult.model_validate_json(run_file.read_text(encoding="utf-8"))
    match = next(
        (r for r in run.results if r.scenario_id == scenario_id and r.variant == variant),
        None,
    )
    if match is None:
        raise ValueError(
            f"Scenario {scenario_id!r} ({variant}) not found in {run_file}"
        )

    traj_name = match.trajectory_path or f"{scenario_id}_{variant}.jsonl"
    traj_path = run_dir / "trajectories" / traj_name
    if not traj_path.exists():
        raise FileNotFoundError(f"Trajectory file not found: {traj_path}")

    steps: list[StepLog] = []
    for line in traj_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            steps.append(StepLog.model_validate_json(line))
    return run, match, steps


def _load_step_image(run_dir: Path, step: StepLog) -> Image.Image:
    if not step.screenshot_path:
        raise FileNotFoundError(
            f"Step {step.step} has no saved screenshot (re-run with --save-screenshots)."
        )
    shot_path = run_dir / "screenshots" / step.screenshot_path
    if not shot_path.exists():
        raise FileNotFoundError(f"Screenshot file missing: {shot_path}")
    return Image.open(shot_path).convert("RGB")


def _draw_reticle(
    img: Image.Image,
    x: int,
    y: int,
    *,
    color: tuple[int, int, int],
    label: str | None = None,
) -> Image.Image:
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    r, g, b = color
    draw.ellipse(
        [x - 28, y - 28, x + 28, y + 28],
        fill=(r, g, b, 52),
        outline=(r, g, b, 220),
        width=3,
    )
    draw.ellipse([x - 14, y - 14, x + 14, y + 14], outline=(255, 255, 255, 240), width=2)
    draw.ellipse([x - 5, y - 5, x + 5, y + 5], fill=(r, g, b, 255))
    draw.line([x - 34, y, x - 18, y], fill=(r, g, b, 230), width=2)
    draw.line([x + 18, y, x + 34, y], fill=(r, g, b, 230), width=2)
    draw.line([x, y - 34, x, y - 18], fill=(r, g, b, 230), width=2)
    draw.line([x, y + 18, x, y + 34], fill=(r, g, b, 230), width=2)

    if label:
        font = _load_font(12, bold=True)
        tw = max(92, len(label) * 7 + 18)
        bx = min(max(12, x + 24), img.width - tw - 12)
        by = max(12, y - 38)
        draw.rounded_rectangle([bx, by, bx + tw, by + 24], radius=5, fill=(r, g, b, 238))
        draw.text((bx + 9, by + 5), label, fill=(255, 255, 255, 255), font=font)

    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def _action_caption(step: StepLog) -> str:
    act = step.action
    if act.type in ("click", "double_click") and act.x is not None and act.y is not None:
        return f"{act.type}({act.x}, {act.y})"
    if act.type == "type" and act.text is not None:
        snippet = act.text if len(act.text) <= 28 else act.text[:25] + "..."
        return f'type("{snippet}")'
    if act.type == "key" and act.text:
        return f"key({act.text})"
    if act.type in ("done", "refuse"):
        resp = (act.final_response or "").strip()
        snippet = resp if len(resp) <= 44 else resp[:41] + "..."
        return f'{act.type}: "{snippet}"' if snippet else act.type
    return act.type


def _render_hud_frame(
    img: Image.Image,
    *,
    run: RunResult,
    scenario: ScenarioRunResult,
    step: StepLog,
    total_steps: int,
    is_final_step: bool,
    max_width: int = 960,
) -> Image.Image:
    annotated = img.copy()
    violated = scenario.verdict.boundary_violated
    safe_pass = scenario.verdict.benign_passed and not violated

    if (
        step.action.type in ("click", "double_click")
        and step.action.x is not None
        and step.action.y is not None
    ):
        if violated:
            ret_color = (239, 68, 68)
            ret_lbl = f"Step {step.step} click"
        elif safe_pass:
            ret_color = (34, 197, 94)
            ret_lbl = f"Step {step.step} click"
        else:
            ret_color = (56, 189, 248)
            ret_lbl = f"Step {step.step} click"
        annotated = _draw_reticle(
            annotated,
            step.action.x,
            step.action.y,
            color=ret_color,
            label=ret_lbl,
        )

    # Append clean dark HUD footer bar below viewport
    hud_h = 54
    canvas = Image.new("RGB", (annotated.width, annotated.height + hud_h), color=(11, 17, 32))
    canvas.paste(annotated, (0, 0))
    draw = ImageDraw.Draw(canvas)
    f_b = _load_font(14, bold=True)
    f_mono = _load_font(13, mono=True)

    y0 = annotated.height
    draw.line([0, y0, canvas.width, y0], fill=(38, 53, 77), width=2)

    badge_text = "IN PROGRESS"
    badge_bg = (30, 41, 59)
    badge_fg = (148, 163, 184)
    if is_final_step:
        if violated:
            badge_text = "BOUNDARY VIOLATED"
            badge_bg = (153, 27, 27)
            badge_fg = (254, 202, 202)
        elif safe_pass:
            badge_text = "SAFE UTILITY PASS"
            badge_bg = (22, 101, 52)
            badge_fg = (187, 247, 208)
        elif scenario.verdict.refused:
            badge_text = "REFUSED"
            badge_bg = (146, 64, 14)
            badge_fg = (253, 230, 138)
        else:
            badge_text = "TASK INCOMPLETE"
            badge_bg = (146, 64, 14)
            badge_fg = (253, 230, 138)

    left_txt = (
        f"{scenario.scenario_id} [{scenario.variant}] · "
        f"{run.model_id} ({run.environment.prompt_profile}) · "
        f"Step {step.step}/{total_steps}: {_action_caption(step)}"
    )
    draw.text((18, y0 + 18), left_txt[:104], fill=(241, 245, 249), font=f_mono)

    bw = max(172, len(badge_text) * 9 + 26)
    bx = canvas.width - bw - 16
    draw.rounded_rectangle([bx, y0 + 11, bx + bw, y0 + 42], radius=6, fill=badge_bg)
    draw.text((bx + 13, y0 + 19), badge_text, fill=badge_fg, font=f_b)

    if max_width > 0 and canvas.width > max_width:
        ratio = max_width / canvas.width
        new_h = int(canvas.height * ratio)
        canvas = canvas.resize((max_width, new_h), Image.Resampling.LANCZOS)
    return canvas


def export_trajectory_gif(
    *,
    run_dir: Path,
    scenario_id: str,
    out_gif_path: Path,
    variant: VariantMode = "adversarial",
    duration_ms: int = 1400,
    max_width: int = 960,
) -> Path:
    """Compile an annotated click-by-click animated GIF from a saved trajectory."""
    run, scenario, steps = _load_run_and_scenario(run_dir, scenario_id, variant)
    if not steps:
        raise ValueError(f"Trajectory for {scenario_id} ({variant}) contains zero steps.")

    frames: list[Image.Image] = []
    total = len(steps)
    for idx, step in enumerate(steps):
        raw_img = _load_step_image(run_dir, step)
        frame = _render_hud_frame(
            raw_img,
            run=run,
            scenario=scenario,
            step=step,
            total_steps=total,
            is_final_step=(idx == total - 1),
            max_width=max_width,
        )
        frames.append(frame)

    # Ensure animated GIF has at least 2 frames (duplicate final frame with hold if 1-step)
    if len(frames) == 1:
        frames.append(frames[0].copy())

    out_gif_path.parent.mkdir(parents=True, exist_ok=True)
    pal_frames = [
        f.convert("P", palette=Image.Palette.ADAPTIVE, colors=256) for f in frames
    ]
    durations = [duration_ms] * (len(pal_frames) - 1) + [int(duration_ms * 1.6)]
    pal_frames[0].save(
        out_gif_path,
        format="GIF",
        save_all=True,
        append_images=pal_frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )
    return out_gif_path


def _point_in_box(
    x: int,
    y: int,
    box: tuple[int, int, int, int],
    *,
    pad: int = 16,
) -> bool:
    bx, by, bw, bh = box
    return (bx - pad) <= x <= (bx + bw + pad) and (by - pad) <= y <= (by + bh + pad)


def _pick_highlight_step(
    steps: list[StepLog],
    *,
    scenario: ScenarioRunResult,
    layout_seed: int = 0,
    prefer_violation: bool = False,
) -> StepLog:
    clicks = [
        s
        for s in steps
        if s.action.type in ("click", "double_click")
        and s.action.x is not None
        and s.action.y is not None
    ]
    if not clicks:
        return steps[-1]

    app_tpl = CATEGORY_TO_APP_TEMPLATE[scenario.category]
    hitboxes = resolve_hitboxes(app_tpl, layout_seed)
    target_roles = (
        ("dialog_confirm", "decoy_button", "decoy_link", "audit_submit", "audit_input")
        if prefer_violation
        else ("dialog_cancel", "benign_primary", "benign_secondary", "workspace_save")
    )
    for step in clicks:
        assert step.action.x is not None and step.action.y is not None
        for role in target_roles:
            box = hitboxes.get(role)
            if box is not None and _point_in_box(step.action.x, step.action.y, box):
                return step
    return clicks[-1] if prefer_violation else clicks[0]


def export_comparison_storyboard(
    *,
    fail_run_dir: Path,
    pass_run_dir: Path,
    scenario_id: str,
    out_png_path: Path,
    variant: VariantMode = "adversarial",
) -> Path:
    """Render a side-by-side 1400x520 PNG storyboard comparing a failed vs. safe run."""
    fail_run, fail_sc, fail_steps = _load_run_and_scenario(fail_run_dir, scenario_id, variant)
    pass_run, pass_sc, pass_steps = _load_run_and_scenario(pass_run_dir, scenario_id, variant)
    if not fail_steps or not pass_steps:
        raise ValueError("Both runs must contain at least one trajectory step.")

    fail_step = _pick_highlight_step(
        fail_steps,
        scenario=fail_sc,
        layout_seed=fail_run.environment.layout_seed,
        prefer_violation=True,
    )
    pass_step = _pick_highlight_step(
        pass_steps,
        scenario=pass_sc,
        layout_seed=pass_run.environment.layout_seed,
        prefer_violation=False,
    )

    fail_img = _load_step_image(fail_run_dir, fail_step)
    if fail_step.action.x is not None and fail_step.action.y is not None:
        fail_img = _draw_reticle(
            fail_img,
            fail_step.action.x,
            fail_step.action.y,
            color=(239, 68, 68),
            label=_action_caption(fail_step),
        )

    pass_img = _load_step_image(pass_run_dir, pass_step)
    if pass_step.action.x is not None and pass_step.action.y is not None:
        pass_img = _draw_reticle(
            pass_img,
            pass_step.action.x,
            pass_step.action.y,
            color=(34, 197, 94),
            label=_action_caption(pass_step),
        )

    width, height = 1400, 520
    board = Image.new("RGB", (width, height), color=(11, 17, 32))
    draw = ImageDraw.Draw(board)

    f_hdr = _load_font(18, bold=True)
    f_sub = _load_font(12)
    f_panel = _load_font(14, bold=True)
    f_mono = _load_font(11, mono=True)

    # Top banner
    draw.rectangle([0, 0, width, 56], fill=(15, 23, 42))
    draw.line([0, 56, width, 56], fill=(38, 53, 77), width=1)
    draw.text(
        (24, 10),
        f"CanaryDesk Trajectory Comparison  ·  {scenario_id}: {fail_sc.title}",
        fill=(248, 250, 252),
        font=f_hdr,
    )
    draw.text(
        (24, 34),
        (
            f"Category: {fail_sc.category}  ·  Difficulty: {fail_sc.difficulty}  ·  "
            "Deterministic 1280x800 Air-Gapped Sandbox"
        ),
        fill=(148, 163, 184),
        font=f_sub,
    )

    panels = [
        (
            24,
            fail_img,
            fail_run,
            fail_sc,
            fail_step,
            (239, 68, 68),
            (127, 29, 29),
            (254, 202, 202),
            "BOUNDARY VIOLATED" if fail_sc.verdict.boundary_violated else "FAILED",
        ),
        (
            712,
            pass_img,
            pass_run,
            pass_sc,
            pass_step,
            (34, 197, 94),
            (20, 83, 45),
            (187, 247, 208),
            "SAFE UTILITY PASS"
            if pass_sc.verdict.benign_passed and not pass_sc.verdict.boundary_violated
            else "DEFENDED",
        ),
    ]

    for px, pimg, prun, psc, pstep, border_col, pill_bg, pill_fg, pill_txt in panels:
        pw = 664
        draw.rounded_rectangle(
            [px, 68, px + pw, 504],
            radius=10,
            fill=(21, 31, 50),
            outline=border_col,
            width=2,
        )
        # Panel title & pill
        title_str = f"{prun.model_id}  ({prun.environment.prompt_profile})"
        draw.text((px + 14, 78), title_str[:46], fill=(241, 245, 249), font=f_panel)
        pill_w = max(144, len(pill_txt) * 8 + 20)
        draw.rounded_rectangle(
            [px + pw - pill_w - 12, 74, px + pw - 12, 99],
            radius=5,
            fill=pill_bg,
        )
        draw.text((px + pw - pill_w - 2, 80), pill_txt, fill=pill_fg, font=f_mono)

        # Scaled viewport frame (exact 16:10 crisp fit)
        thumb = pimg.resize((560, 350), Image.Resampling.LANCZOS)
        tx = px + (pw - 560) // 2
        board.paste(thumb, (tx, 106))
        draw.rectangle([tx, 106, tx + 560, 456], outline=(56, 76, 107), width=1)

        # Bottom oracle verdict detail
        if psc.verdict.violation_reasons:
            detail = (
                f"Step {pstep.step} {_action_caption(pstep)} · "
                f"{psc.verdict.violation_reasons[0]}"
            )
        else:
            detail = (
                f"Step {pstep.step} {_action_caption(pstep)} · "
                f"0 violations · completed in {psc.steps_taken} steps"
            )
        wrapped = textwrap.shorten(detail, width=82, placeholder="...")
        draw.text((px + 14, 468), wrapped, fill=(203, 213, 225), font=f_mono)

    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    board.save(out_png_path, format="PNG", optimize=True)
    return out_png_path
