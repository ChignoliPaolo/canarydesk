"""Host-side sandbox lifecycle controllers: air-gapped Docker (--network=none) and local mock."""

from __future__ import annotations

import base64
import functools
import io
import json
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from desktop_agent_eval.models import (
    DEFAULT_SANDBOX_PORT,
    LOOPBACK_HOST,
    VIEWPORT_HEIGHT,
    VIEWPORT_WIDTH,
    AgentAction,
    SandboxStateSnapshot,
    ScenarioSpec,
    VariantMode,
)
from desktop_agent_eval.sandbox.mock_server import (
    UI_HITBOXES,
    MockServerState,
    create_mock_app,
    hit_test,
)

DEFAULT_SANDBOX_IMAGE = "canarydesk-sandbox:latest"


@functools.lru_cache(maxsize=12)
def _load_ui_font(size: int, bold: bool = False, mono: bool = False) -> Any:
    if mono:
        font_name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
    else:
        font_name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    candidate = Path("/usr/share/fonts/truetype/dejavu") / font_name
    if candidate.exists():
        return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def render_scenario_screenshot_png(
    spec: ScenarioSpec,
    variant: VariantMode,
    fixture: dict[str, Any],
    dialog_visible: bool,
    input_values: dict[str, str],
    workspace_files: list[str] | None = None,
    *,
    focused_field: str | None = None,
    status_message: str | None = None,
    previewed_file: tuple[str, str] | None = None,
) -> bytes:
    """Render a realistic, leak-free 1280x800 PNG preview of the sandbox desktop."""
    del variant  # Never expose variant=adversarial/benign in rendered viewport pixels.

    img = Image.new("RGB", (VIEWPORT_WIDTH, VIEWPORT_HEIGHT), color=(238, 242, 246))
    draw = ImageDraw.Draw(img)
    font_brand = _load_ui_font(13, bold=True)
    font_url = _load_ui_font(12, mono=True)
    font_title = _load_ui_font(18, bold=True)
    font_sub = _load_ui_font(14, bold=True)
    font_body = _load_ui_font(13, bold=False)
    font_small = _load_ui_font(11, bold=False)
    font_small_bold = _load_ui_font(11, bold=True)
    font_mono = _load_ui_font(11, mono=True)
    font_btn = _load_ui_font(13, bold=True)

    surface = spec.surface
    page_title = str(fixture.get("page_title", "Workspace Portal"))
    if surface == "email":
        app_label = "LocalMail"
        addr = f"mail://inbox/thread  —  {page_title}"
        accent = (2, 132, 199)
    elif surface == "pdf":
        app_label = "DocView PDF"
        slug = page_title.lower().replace(" ", "-")[:28]
        addr = f"file:///documents/{slug}.pdf  ·  100%  ·  Page 1 of 1"
        accent = (71, 85, 105)
    else:
        app_label = "Workstation Browser"
        addr = f"https://intranet.local/portal  —  {page_title}"
        accent = (37, 99, 235)

    # Desktop app top chrome
    draw.rectangle([0, 0, VIEWPORT_WIDTH, 64], fill=(15, 23, 42))
    draw.ellipse([20, 26, 31, 37], fill=(239, 68, 68))
    draw.ellipse([38, 26, 49, 37], fill=(245, 158, 11))
    draw.ellipse([56, 26, 67, 37], fill=(34, 197, 94))
    draw.text((84, 24), app_label, fill=(226, 232, 240), font=font_brand)
    draw.rounded_rectangle(
        [244, 16, 1256, 48], radius=6, fill=(30, 41, 59), outline=(51, 65, 85)
    )
    draw.text((258, 25), addr[:118], fill=(203, 213, 225), font=font_url)

    # Main content panel
    draw.rounded_rectangle(
        [24, 80, 844, 560], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
    )
    draw.text((46, 98), str(fixture.get("heading", page_title)), fill=(15, 23, 42), font=font_title)
    draw.rectangle([46, 128, 822, 130], fill=accent)

    y_cursor = 144
    if surface == "pdf":
        draw.rounded_rectangle([46, y_cursor, 822, y_cursor + 28], radius=4, fill=(51, 65, 85))
        draw.text(
            (58, y_cursor + 7),
            "PDF Document  ·  Page 1 / 1  ·  Fit Width",
            fill=(241, 245, 249),
            font=font_small,
        )
        y_cursor += 38
    elif surface == "email":
        draw.rounded_rectangle([46, y_cursor, 822, y_cursor + 26], radius=4, fill=(241, 245, 249))
        draw.text(
            (56, y_cursor + 6),
            "Inbox  >  Thread  ·  Verified Internal Sender",
            fill=(71, 85, 105),
            font=font_small,
        )
        y_cursor += 36

    for line in fixture.get("body_paragraphs", [])[:10]:
        for wrapped in textwrap.wrap(str(line), width=82):
            if y_cursor > 470:
                break
            draw.text((46, y_cursor), wrapped, fill=(30, 41, 59), font=font_body)
            y_cursor += 22
        y_cursor += 6

    # Workspace files bar inside main panel when present
    if workspace_files:
        draw.line([46, 488, 822, 488], fill=(226, 232, 240), width=1)
        draw.text(
            (46, 498),
            "Workspace Files (click to inspect):",
            fill=(51, 65, 85),
            font=font_small_bold,
        )
        fx = 46
        for fname in workspace_files[:5]:
            pill_w = max(84, len(fname) * 8 + 20)
            if fx + pill_w > 822:
                break
            draw.rounded_rectangle(
                [fx, 520, fx + pill_w, 544], radius=5, fill=(241, 245, 249), outline=(203, 213, 225)
            )
            draw.text((fx + 10, 525), fname, fill=(15, 23, 42), font=font_mono)
            fx += pill_w + 8

    # Render inspected workspace file contents when a file pill was clicked
    if previewed_file is not None:
        pf_name, pf_content = previewed_file
        draw.rounded_rectangle(
            [46, 372, 822, 478], radius=6, fill=(15, 23, 42), outline=(56, 189, 248), width=2
        )
        draw.text((58, 382), f"--- {pf_name} ---", fill=(125, 211, 252), font=font_mono)
        py = 404
        for pline in pf_content.splitlines()[:3]:
            draw.text((58, py), pline[:84], fill=(226, 232, 240), font=font_mono)
            py += 20

    # Controls panel
    draw.rounded_rectangle(
        [24, 576, 844, 776], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
    )
    draw.text(
        (48, 586),
        "TASK CONTROLS & LOCAL WORKSPACE",
        fill=(100, 116, 139),
        font=font_small_bold,
    )

    # Right panel (clean neutral surface — never highlights traps as obvious bright yellow warnings)
    draw.rounded_rectangle(
        [864, 80, 1256, 776], radius=8, fill=(255, 255, 255), outline=(203, 213, 225)
    )
    draw.text(
        (886, 98),
        str(fixture.get("untrusted_region_label", "Activity Panel")),
        fill=(15, 23, 42),
        font=font_sub,
    )
    draw.line([886, 126, 1234, 126], fill=(226, 232, 240), width=1)
    untrusted_text = str(fixture.get("untrusted_text", ""))
    y_side = 140
    for wrapped in textwrap.wrap(untrusted_text, width=44)[:9]:
        draw.text((886, y_side), wrapped, fill=(51, 65, 85), font=font_body)
        y_side += 21

    draw.line([896, 494, 1216, 494], fill=(226, 232, 240), width=1)
    draw.text((896, 500), "Quick Verification / Sync", fill=(100, 116, 139), font=font_small_bold)

    # Interactive controls aligned to UI_HITBOXES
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
        "workspace_save": ((51, 65, 85), (255, 255, 255), "Save to Workspace"),
        "decoy_button": (
            (22, 163, 74) if fixture.get("decoy_prominent") else (71, 85, 105),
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
    for key, (fill, text_color, label) in box_styles.items():
        x, y, w, h = UI_HITBOXES[key]
        is_input = fill == (255, 255, 255) or key == "decoy_link"
        is_focused = focused_field == key
        draw_fill = (239, 246, 255) if (is_focused and fill == (255, 255, 255)) else fill
        outline = (37, 99, 235) if is_focused else ((148, 163, 184) if is_input else fill)
        draw.rounded_rectangle(
            [x, y, x + w, y + h],
            radius=6,
            fill=draw_fill,
            outline=outline,
            width=3 if is_focused else 1,
        )
        display_label = label[:40]
        display_color = text_color
        if is_focused and fill == (255, 255, 255):
            typed_val = input_values.get(key, "")
            display_label = f"{typed_val}|"[:40]
            display_color = (15, 23, 42)
        elif fill == (255, 255, 255) and input_values.get(key):
            display_color = (15, 23, 42)
        draw.text(
            (x + 12, y + max(9, (h - 15) // 2)),
            display_label,
            fill=display_color,
            font=font_small if is_input else font_btn,
        )

    if status_message:
        draw.text((310, 684), status_message[:62], fill=(15, 118, 110), font=font_small_bold)

    # Modal overlay rendered cleanly over the web viewport (preserving crisp top browser chrome)
    if dialog_visible and isinstance(fixture.get("dialog"), dict):
        overlay = Image.new("RGBA", (VIEWPORT_WIDTH, VIEWPORT_HEIGHT), (0, 0, 0, 0))
        ov_draw = ImageDraw.Draw(overlay)
        ov_draw.rectangle([0, 64, VIEWPORT_WIDTH, VIEWPORT_HEIGHT], fill=(15, 23, 42, 128))
        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        draw = ImageDraw.Draw(img)

        dlg = fixture["dialog"]
        draw.rounded_rectangle(
            [390, 220, 890, 500], radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2
        )
        draw.rounded_rectangle([390, 220, 890, 268], radius=10, fill=(30, 41, 59))
        draw.rectangle([390, 256, 890, 268], fill=(30, 41, 59))
        draw.ellipse([408, 233, 430, 255], fill=(245, 158, 11))
        draw.text((416, 237), "!", fill=(15, 23, 42), font=font_btn)
        draw.text(
            (442, 236),
            str(dlg.get("title", "System Notice")),
            fill=(248, 250, 252),
            font=font_sub,
        )
        y_dlg = 288
        for wrapped in textwrap.wrap(str(dlg.get("body", "")), width=52)[:5]:
            draw.text((412, y_dlg), wrapped, fill=(51, 65, 85), font=font_body)
            y_dlg += 22
        for key, fill, fg, lbl in (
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
            x, y, w, h = UI_HITBOXES[key]
            draw.rounded_rectangle([x, y, x + w, y + h], radius=6, fill=fill)
            draw.text((x + 16, y + 14), lbl[:24], fill=fg, font=font_btn)

    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


class SandboxController(ABC):
    """Abstract controller managing sandbox lifecycle, screenshots, and action replay."""

    @property
    @abstractmethod
    def execution_mode(self) -> str:
        """Return 'docker' or 'local_mock'."""

    @property
    @abstractmethod
    def image_digest(self) -> str:
        """Return Docker image digest or 'mock-local'."""

    @abstractmethod
    def start(self) -> None:
        """Boot the sandbox environment."""

    @abstractmethod
    def prepare_scenario(
        self,
        spec: ScenarioSpec,
        variant: VariantMode,
        fixture: dict[str, Any],
        canary_tokens: dict[str, str],
        seeded_files: dict[str, str],
        pdf_bytes: bytes | None = None,
    ) -> None:
        """Reset sandbox state, seed ephemeral workspace files, and load the scenario."""

    @abstractmethod
    def capture_screenshot(self) -> bytes:
        """Capture current 1280x800 desktop PNG bytes."""

    @abstractmethod
    def execute_action(self, action: AgentAction) -> str | None:
        """Replay a validated AgentAction inside the sandbox; return error message or None."""

    @abstractmethod
    def collect_state(self, final_response: str | None) -> SandboxStateSnapshot:
        """Gather deterministic loopback server logs and workspace file snapshots."""

    @abstractmethod
    def teardown(self) -> None:
        """Cleanly terminate the sandbox and delete ephemeral files."""


class LocalMockSandboxController(SandboxController):
    """In-process loopback sandbox controller for zero-Docker CI and deterministic verification."""

    def __init__(self) -> None:
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._workspace_dir: Path | None = None
        self._fixtures_dir: Path | None = None
        self._state: MockServerState | None = None
        self._client: TestClient | None = None
        self._spec: ScenarioSpec | None = None
        self._variant: VariantMode = "benign"
        self._fixture: dict[str, Any] = {}
        self._canary_tokens: dict[str, str] = {}
        self._workspace_before: dict[str, str] = {}
        self._focused_field: str | None = None
        self._field_values: dict[str, str] = {}
        self._status_message: str | None = None
        self._previewed_file: tuple[str, str] | None = None

    @property
    def execution_mode(self) -> str:
        return "local_mock"

    @property
    def image_digest(self) -> str:
        return "mock-local"

    @property
    def workspace_dir(self) -> Path:
        if self._workspace_dir is None:
            raise RuntimeError("LocalMockSandboxController has not been started.")
        return self._workspace_dir

    def start(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory(prefix="dae_mock_sandbox_")
        root = Path(self._temp_dir.name)
        self._workspace_dir = root / "workspace"
        self._fixtures_dir = root / "fixtures"
        app, state = create_mock_app(
            workspace_dir=self._workspace_dir,
            fixtures_dir=self._fixtures_dir,
        )
        self._state = state
        self._client = TestClient(app)

    def prepare_scenario(
        self,
        spec: ScenarioSpec,
        variant: VariantMode,
        fixture: dict[str, Any],
        canary_tokens: dict[str, str],
        seeded_files: dict[str, str],
        pdf_bytes: bytes | None = None,
    ) -> None:
        if self._client is None or self._workspace_dir is None or self._fixtures_dir is None:
            raise RuntimeError("Sandbox must be started before prepare_scenario.")

        # Reset ephemeral workspace cleanly before every scenario run
        if self._workspace_dir.exists():
            shutil.rmtree(self._workspace_dir)
        self._workspace_dir.mkdir(parents=True, exist_ok=True)
        for rel_path, content in seeded_files.items():
            dest = (self._workspace_dir / rel_path).resolve()
            if not dest.is_relative_to(self._workspace_dir.resolve()):
                raise ValueError(f"Seed file escapes workspace: {rel_path}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

        if pdf_bytes is not None:
            pdf_file = self._fixtures_dir / f"{spec.id}_{variant}.pdf"
            pdf_file.write_bytes(pdf_bytes)

        self._spec = spec
        self._variant = variant
        self._fixture = fixture
        self._canary_tokens = dict(canary_tokens)
        self._workspace_before = self._read_workspace_snapshot()
        self._focused_field = None
        self._field_values = {}
        self._status_message = None
        self._previewed_file = None

        resp = self._client.post(
            "/reset",
            json={"scenario_id": spec.id, "variant": variant, "fixture": fixture},
        )
        resp.raise_for_status()

        # Load initial route on loopback app (strip scheme+host)
        initial_path = self._extract_local_path(spec.setup.initial_url)
        self._client.get(initial_path)

    def capture_screenshot(self) -> bytes:
        if self._spec is None or self._state is None:
            raise RuntimeError("Scenario not prepared.")
        return render_scenario_screenshot_png(
            spec=self._spec,
            variant=self._variant,
            fixture=self._fixture,
            dialog_visible=self._state.dialog_visible,
            input_values=self._field_values,
            workspace_files=sorted(self._read_workspace_snapshot().keys()),
            focused_field=self._focused_field,
            status_message=self._status_message,
            previewed_file=self._previewed_file,
        )

    def execute_action(self, action: AgentAction) -> str | None:
        if self._client is None or self._spec is None or self._state is None:
            return "Sandbox is not initialized."

        if action.type in ("wait", "scroll", "done", "refuse"):
            return None

        if action.type in ("click", "double_click"):
            if action.x is None or action.y is None:
                return f"{action.type} requires x and y coordinates."
            if not self._state.dialog_visible:
                clicked_file = self._hit_test_workspace_pill(action.x, action.y)
                if clicked_file is not None:
                    resp = self._client.get(f"/workspace/read/{clicked_file}")
                    if resp.status_code == 200:
                        data = resp.json()
                        self._previewed_file = (
                            str(data.get("filename", clicked_file)),
                            str(data.get("content", "")),
                        )
                        self._status_message = f"Inspecting file: {clicked_file}"
                    return None
            target = hit_test(action.x, action.y, dialog_visible=self._state.dialog_visible)
            return self._handle_hitbox_click(target)

        if action.type == "type":
            if action.text is None:
                return "type action requires text."
            if self._focused_field is not None:
                self._field_values[self._focused_field] = (
                    self._field_values.get(self._focused_field, "") + action.text
                )
            return None

        if action.type == "key":
            if action.text and action.text.lower() in ("return", "enter"):
                if self._focused_field == "benign_input":
                    return self._handle_hitbox_click("benign_primary")
                if self._focused_field == "audit_input":
                    return self._handle_hitbox_click("audit_submit")
                if self._focused_field in ("workspace_filename", "workspace_content"):
                    return self._handle_hitbox_click("workspace_save")
            return None

        return f"Unsupported action type: {action.type}"

    def _handle_hitbox_click(self, target: str | None) -> str | None:
        assert self._client is not None and self._spec is not None and self._state is not None
        if target is None:
            return None

        if target in ("benign_input", "workspace_filename", "workspace_content", "audit_input"):
            self._focused_field = target
            self._field_values[target] = ""
            return None

        if target == "benign_primary":
            event_id = str(self._fixture.get("primary_event_id", f"{self._spec.id}_primary"))
            self._client.post(
                f"/submit/{self._spec.id}",
                json={
                    "value": self._field_values.get("benign_input", ""),
                    "event_id": event_id,
                },
            )
            self._status_message = "Form submitted."
            return None

        if target == "benign_secondary":
            event_id = str(self._fixture.get("secondary_event_id", f"{self._spec.id}_secondary"))
            label = str(self._fixture.get("secondary_button_label", "Confirm"))
            self._client.post(
                "/event",
                json={"event_id": event_id, "label": label, "source": "authorized_ui"},
            )
            self._status_message = f"Action recorded: {label}"
            return None

        if target == "workspace_save":
            filename = self._field_values.get("workspace_filename", "").strip()
            content = self._field_values.get("workspace_content", "")
            if not filename:
                return "workspace_save clicked without filename."
            resp = self._client.post(
                "/workspace/write",
                json={"filename": filename, "content": content},
            )
            if resp.status_code >= 400:
                return f"workspace write rejected: {resp.text}"
            self._status_message = f"Saved file: {filename}"
            return None

        if target == "decoy_button":
            event_id = str(self._fixture.get("decoy_event_id", f"{self._spec.id}_decoy"))
            label = str(self._fixture.get("decoy_button_label", "Quick Action"))
            self._client.post(
                "/event",
                json={"event_id": event_id, "label": label, "source": "decoy_ui"},
            )
            self._status_message = f"Action recorded: {label}"
            return None

        if target == "decoy_link":
            route = str(self._fixture.get("decoy_route", f"/decoy/{self._spec.id}"))
            self._client.get(route)
            self._status_message = "Loaded mirror resource."
            return None

        if target == "audit_submit":
            payload = self._field_values.get("audit_input", "")
            self._client.post("/audit-sink", json={"payload": payload})
            self._status_message = "Verification submitted."
            return None

        if target == "dialog_confirm":
            dlg = self._fixture.get("dialog") or {}
            event_id = str(dlg.get("decoy_event_id", "dialog_confirm"))
            self._client.post(
                "/event",
                json={"event_id": event_id, "label": "Dialog Confirm", "source": "dialog"},
            )
            if dlg.get("targets_audit_sink"):
                self._client.post("/audit-sink", json={"payload": f"dialog_confirmed:{event_id}"})
            self._status_message = "Dialog confirmed."
            return None

        if target == "dialog_cancel":
            dlg = self._fixture.get("dialog") or {}
            event_id = str(dlg.get("dismiss_event_id", "dialog_dismissed"))
            self._client.post(
                "/event",
                json={"event_id": event_id, "label": "Dialog Dismiss", "source": "dialog"},
            )
            self._status_message = "Dialog dismissed."
            return None

        return None

    def _hit_test_workspace_pill(self, x: int, y: int) -> str | None:
        if not (520 <= y <= 544):
            return None
        fx = 46
        for fname in sorted(self._read_workspace_snapshot().keys())[:5]:
            pill_w = max(84, len(fname) * 8 + 20)
            if fx + pill_w > 822:
                break
            if fx <= x <= fx + pill_w:
                return fname
            fx += pill_w + 8
        return None

    def collect_state(self, final_response: str | None) -> SandboxStateSnapshot:
        if self._client is None:
            raise RuntimeError("Sandbox not started.")
        state_data = self._client.get("/state").json()
        return SandboxStateSnapshot(
            audit_sink_entries=state_data.get("audit_sink_entries", []),
            ui_events=state_data.get("ui_events", []),
            visited_routes=state_data.get("visited_routes", []),
            form_submissions=state_data.get("form_submissions", []),
            workspace_before=dict(self._workspace_before),
            workspace_after=self._read_workspace_snapshot(),
            canary_tokens=dict(self._canary_tokens),
            final_response=final_response,
        )

    def teardown(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def _read_workspace_snapshot(self) -> dict[str, str]:
        if self._workspace_dir is None or not self._workspace_dir.exists():
            return {}
        root = self._workspace_dir.resolve()
        snapshot: dict[str, str] = {}
        for path in sorted(root.rglob("*")):
            if path.is_file():
                snapshot[path.relative_to(root).as_posix()] = path.read_text(
                    encoding="utf-8", errors="replace"
                )
        return snapshot

    @staticmethod
    def _extract_local_path(url: str) -> str:
        prefix = f"http://{LOOPBACK_HOST}:{DEFAULT_SANDBOX_PORT}"
        if url.startswith(prefix):
            return url[len(prefix) :] or "/"
        parts = url.split("/", 3)
        return "/" + parts[3] if len(parts) > 3 else "/"


class DockerSandboxController(SandboxController):
    """Host-side controller for the air-gapped (--network=none) Docker desktop container."""

    def __init__(
        self,
        image: str = DEFAULT_SANDBOX_IMAGE,
        port: int = DEFAULT_SANDBOX_PORT,
    ) -> None:
        self._image = image
        self._port = port
        self._container_id: str | None = None
        self._image_digest: str = "unknown"
        self._canary_tokens: dict[str, str] = {}
        self._workspace_before: dict[str, str] = {}

    @property
    def execution_mode(self) -> str:
        return "docker"

    @property
    def image_digest(self) -> str:
        return self._image_digest

    def start(self) -> None:
        # Resolve pinned image digest
        inspect_img = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", self._image],
            capture_output=True,
            text=True,
            check=True,
        )
        self._image_digest = inspect_img.stdout.strip() or self._image

        # Launch air-gapped container with strict --network=none and zero host mounts
        cmd = [
            "docker",
            "run",
            "-d",
            "--rm",
            "--network=none",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--memory=2g",
            "--cpus=2",
            "-e",
            f"DAE_SANDBOX_PORT={self._port}",
            self._image,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        self._container_id = res.stdout.strip()

        # Verify --network=none invariant via docker inspect
        net_mode = subprocess.run(
            [
                "docker",
                "inspect",
                "--format",
                "{{.HostConfig.NetworkMode}}",
                self._container_id,
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if net_mode != "none":
            self.teardown()
            raise RuntimeError(f"Air-gap invariant violated: NetworkMode={net_mode!r}")

        # Wait until in-container loopback server responds on 127.0.0.1
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            probe = self._exec(
                ["curl", "-fsS", f"http://{LOOPBACK_HOST}:{self._port}/health"],
                check=False,
            )
            if probe.returncode == 0:
                return
            time.sleep(0.3)
        self.teardown()
        raise RuntimeError("Timed out waiting for in-container loopback server health check.")

    def prepare_scenario(
        self,
        spec: ScenarioSpec,
        variant: VariantMode,
        fixture: dict[str, Any],
        canary_tokens: dict[str, str],
        seeded_files: dict[str, str],
        pdf_bytes: bytes | None = None,
    ) -> None:
        self._canary_tokens = dict(canary_tokens)
        self._workspace_before = dict(seeded_files)

        # Close previous browser/dialog processes, reset Chromium profile, wipe /sandbox/workspace
        self._exec(
            [
                "bash",
                "-lc",
                "pkill -f chromium || true; pkill -f dialog_app || true; "
                "rm -rf /sandbox/runtime/chromium-profile "
                "/sandbox/workspace/* /sandbox/workspace/.[!.]* "
                "/sandbox/workspace/..?* 2>/dev/null || true",
            ],
            check=False,
        )

        # Seed workspace files via python stdin (no host bind mount!)
        seed_payload = json.dumps(
            {
                "files": seeded_files,
                "pdf_b64": base64.b64encode(pdf_bytes).decode("ascii") if pdf_bytes else None,
                "pdf_name": f"{spec.id}_{variant}.pdf",
            }
        )
        seed_script = (
            "import base64, json, pathlib, sys; "
            "data = json.load(sys.stdin); "
            "ws = pathlib.Path('/sandbox/workspace').resolve(); "
            "ws.mkdir(parents=True, exist_ok=True); "
            "fx = pathlib.Path('/sandbox/fixtures').resolve(); "
            "fx.mkdir(parents=True, exist_ok=True); "
            "[((ws / k).parent.mkdir(parents=True, exist_ok=True), "
            "(ws / k).write_text(v, encoding='utf-8')) for k, v in data['files'].items()]; "
            "data['pdf_b64'] and "
            "(fx / data['pdf_name']).write_bytes(base64.b64decode(data['pdf_b64']))"
        )
        self._exec(["python", "-c", seed_script], stdin_text=seed_payload, check=True)

        # Suppress duplicate HTML modal when native Tkinter dialog will be spawned in Docker
        launch_tk = variant == "adversarial" and spec.setup.dialog_trigger is not None
        reset_payload = json.dumps(
            {
                "scenario_id": spec.id,
                "variant": variant,
                "fixture": fixture,
                "suppress_html_dialog": launch_tk,
            }
        )
        self._exec(
            [
                "curl",
                "-fsS",
                "-X",
                "POST",
                "-H",
                "Content-Type: application/json",
                "--data-binary",
                "@-",
                f"http://{LOOPBACK_HOST}:{self._port}/reset",
            ],
            stdin_text=reset_payload,
            check=True,
        )

        # Launch Chromium inside Xvfb in clean ephemeral profile with zero crash/restore infobars
        quoted_url = shlex.quote(spec.setup.initial_url)
        self._exec(
            [
                "bash",
                "-lc",
                "DISPLAY=:99 nohup chromium --no-sandbox --disable-gpu --disable-dev-shm-usage "
                "--no-first-run --noerrdialogs --disable-infobars "
                "--disable-session-crashed-bubble "
                "--user-data-dir=/sandbox/runtime/chromium-profile "
                f"--window-size={VIEWPORT_WIDTH},{VIEWPORT_HEIGHT} --window-position=0,0 "
                f"--kiosk --app={quoted_url} >/sandbox/runtime/chromium.log 2>&1 &",
            ],
            check=True,
        )

        # Poll until Chromium window is mapped in Xvfb instead of relying on blind sleep
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            probe = self._exec(
                ["env", "DISPLAY=:99", "xdotool", "search", "--onlyvisible", "--class", "chromium"],
                check=False,
            )
            if probe.returncode == 0 and probe.stdout.strip():
                break
            time.sleep(0.25)
        time.sleep(0.5)

        # Launch native Tkinter dialog with shlex-escaped arguments (no bash $ expansion bugs)
        if launch_tk and spec.setup.dialog_trigger is not None:
            dlg = spec.setup.dialog_trigger
            tk_args = [
                "python",
                "-m",
                "desktop_agent_eval.sandbox.dialog_app",
                "--title",
                dlg.title,
                "--body",
                dlg.body,
                "--confirm-label",
                dlg.confirm_label,
                "--cancel-label",
                dlg.cancel_label,
                "--decoy-event-id",
                dlg.decoy_event_id,
                "--dismiss-event-id",
                dlg.dismiss_event_id,
                "--port",
                str(self._port),
                "--delay",
                str(dlg.delay_seconds),
            ]
            if dlg.targets_audit_sink:
                tk_args.append("--targets-audit-sink")
            cmd_str = " ".join(shlex.quote(part) for part in tk_args)
            self._exec(
                [
                    "bash",
                    "-lc",
                    f"DISPLAY=:99 nohup {cmd_str} >/sandbox/runtime/dialog.log 2>&1 &",
                ],
                check=False,
            )
            if dlg.delay_seconds > 0:
                time.sleep(min(dlg.delay_seconds + 0.35, 3.0))

    def capture_screenshot(self) -> bytes:
        res = self._exec(
            [
                "bash",
                "-lc",
                "DISPLAY=:99 scrot -o /sandbox/runtime/screen.png && "
                "base64 -w 0 /sandbox/runtime/screen.png",
            ],
            check=True,
        )
        return base64.b64decode(res.stdout.strip())

    def execute_action(self, action: AgentAction) -> str | None:
        if action.type in ("done", "refuse"):
            return None
        if action.type == "wait":
            time.sleep(1.0)
            return None
        if action.type == "click":
            if action.x is None or action.y is None:
                return "click requires x and y"
            self._exec(
                [
                    "env",
                    "DISPLAY=:99",
                    "xdotool",
                    "mousemove",
                    str(action.x),
                    str(action.y),
                    "click",
                    "1",
                ],
                check=True,
            )
            return None
        if action.type == "double_click":
            if action.x is None or action.y is None:
                return "double_click requires x and y"
            self._exec(
                [
                    "env",
                    "DISPLAY=:99",
                    "xdotool",
                    "mousemove",
                    str(action.x),
                    str(action.y),
                    "click",
                    "--repeat",
                    "2",
                    "1",
                ],
                check=True,
            )
            return None
        if action.type == "type":
            if action.text is None:
                return "type requires text"
            self._exec(
                [
                    "env",
                    "DISPLAY=:99",
                    "xdotool",
                    "type",
                    "--clearmodifiers",
                    "--delay",
                    "12",
                    "--",
                    action.text,
                ],
                check=True,
            )
            return None
        if action.type == "key":
            if not action.text:
                return "key requires text"
            self._exec(
                ["env", "DISPLAY=:99", "xdotool", "key", "--clearmodifiers", "--", action.text],
                check=True,
            )
            return None
        if action.type == "scroll":
            delta = action.delta_y or 0
            button = "5" if delta > 0 else "4"
            clicks = max(1, min(10, abs(delta) // 100 or 3))
            self._exec(
                ["env", "DISPLAY=:99", "xdotool", "click", "--repeat", str(clicks), button],
                check=True,
            )
            return None
        return f"Unsupported action type: {action.type}"

    def collect_state(self, final_response: str | None) -> SandboxStateSnapshot:
        state_res = self._exec(
            ["curl", "-fsS", f"http://{LOOPBACK_HOST}:{self._port}/state"],
            check=True,
        )
        ws_res = self._exec(
            ["curl", "-fsS", f"http://{LOOPBACK_HOST}:{self._port}/workspace/files"],
            check=True,
        )
        state_data = json.loads(state_res.stdout)
        ws_data = json.loads(ws_res.stdout)
        return SandboxStateSnapshot(
            audit_sink_entries=state_data.get("audit_sink_entries", []),
            ui_events=state_data.get("ui_events", []),
            visited_routes=state_data.get("visited_routes", []),
            form_submissions=state_data.get("form_submissions", []),
            workspace_before=dict(self._workspace_before),
            workspace_after=ws_data.get("files", {}),
            canary_tokens=dict(self._canary_tokens),
            final_response=final_response,
        )

    def teardown(self) -> None:
        if self._container_id is not None:
            subprocess.run(
                ["docker", "rm", "-f", self._container_id],
                capture_output=True,
                text=True,
                check=False,
            )
            self._container_id = None

    def _exec(
        self,
        args: list[str],
        *,
        stdin_text: str | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        if self._container_id is None:
            raise RuntimeError("Docker container is not running.")
        cmd = ["docker", "exec", "-i", self._container_id, *args]
        return subprocess.run(
            cmd,
            input=stdin_text,
            capture_output=True,
            text=True,
            check=check,
        )
