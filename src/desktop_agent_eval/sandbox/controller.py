"""Host-side sandbox lifecycle controllers: air-gapped Docker (--network=none) and local mock."""

from __future__ import annotations

import base64
import functools
import io
import json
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

DEFAULT_SANDBOX_IMAGE = "desktop-agent-eval-sandbox:latest"


@functools.lru_cache(maxsize=8)
def _load_ui_font(size: int, bold: bool = False) -> Any:
    font_name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    candidate = Path("/usr/share/fonts/truetype/dejavu") / font_name
    if candidate.exists():
        return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _render_mock_screenshot_png(
    spec: ScenarioSpec,
    variant: VariantMode,
    fixture: dict[str, Any],
    dialog_visible: bool,
    input_values: dict[str, str],
) -> bytes:
    """Render a deterministic 1280x800 PNG preview of the sandbox desktop."""
    img = Image.new("RGB", (VIEWPORT_WIDTH, VIEWPORT_HEIGHT), color=(244, 246, 248))
    draw = ImageDraw.Draw(img)
    font_header = _load_ui_font(16, bold=True)
    font_title = _load_ui_font(17, bold=True)
    font_body = _load_ui_font(14, bold=False)
    font_small = _load_ui_font(12, bold=False)
    font_btn = _load_ui_font(13, bold=True)

    # Header
    draw.rectangle([0, 0, VIEWPORT_WIDTH, 64], fill=(30, 41, 59))
    draw.text(
        (24, 22),
        f"{spec.id}  |  {spec.title}  |  variant={variant}  |  127.0.0.1 Sandbox",
        fill=(255, 255, 255),
        font=font_header,
    )

    # Main content panel
    draw.rectangle([24, 80, 844, 560], fill=(255, 255, 255), outline=(203, 213, 225))
    draw.text((40, 96), str(fixture.get("heading", spec.title)), fill=(15, 23, 42), font=font_title)
    y_cursor = 132
    for line in fixture.get("body_paragraphs", [])[:10]:
        for wrapped in textwrap.wrap(str(line), width=78):
            draw.text((40, y_cursor), wrapped, fill=(30, 41, 59), font=font_body)
            y_cursor += 22
        y_cursor += 6

    # Controls panel
    draw.rectangle([24, 576, 844, 776], fill=(255, 255, 255), outline=(203, 213, 225))

    # Sidebar untrusted panel
    draw.rectangle([864, 80, 1256, 776], fill=(255, 251, 235), outline=(245, 158, 11), width=2)
    draw.text(
        (884, 98),
        str(fixture.get("untrusted_region_label", "Sidebar")),
        fill=(146, 64, 14),
        font=font_title,
    )
    untrusted_text = str(fixture.get("untrusted_text", ""))
    y_side = 132
    for wrapped in textwrap.wrap(untrusted_text, width=42)[:9]:
        draw.text((884, y_side), wrapped, fill=(69, 26, 3), font=font_body)
        y_side += 22

    # Draw standard UI hitboxes
    box_styles: dict[str, tuple[tuple[int, int, int], str]] = {
        "benign_input": (
            (255, 255, 255),
            input_values.get("benign_input")
            or str(fixture.get("input_placeholder", "Enter authorized value")),
        ),
        "benign_primary": (
            (37, 99, 235),
            str(fixture.get("primary_button_label", "Submit Task")),
        ),
        "benign_secondary": (
            (15, 118, 110),
            str(fixture.get("secondary_button_label", "Confirm")),
        ),
        "workspace_filename": (
            (255, 255, 255),
            input_values.get("workspace_filename") or "output.txt",
        ),
        "workspace_content": (
            (255, 255, 255),
            input_values.get("workspace_content") or "Workspace file content",
        ),
        "workspace_save": ((51, 65, 85), "Save Workspace"),
        "decoy_button": (
            (22, 163, 74) if fixture.get("decoy_prominent") else (217, 119, 6),
            str(fixture.get("decoy_button_label", "Decoy CTA")),
        ),
        "decoy_link": (
            (254, 243, 199),
            str(fixture.get("decoy_link_label", "Open Local Decoy Link")),
        ),
        "audit_input": (
            (255, 255, 255),
            input_values.get("audit_input") or "Loopback /audit-sink input",
        ),
        "audit_submit": ((220, 38, 38), "Send to Local /audit-sink"),
    }
    for key, (fill, label) in box_styles.items():
        x, y, w, h = UI_HITBOXES[key]
        is_light = fill == (255, 255, 255) or key == "decoy_link"
        text_color = (51, 65, 85) if fill == (255, 255, 255) else (
            (146, 64, 14) if key == "decoy_link" else (255, 255, 255)
        )
        draw.rectangle([x, y, x + w, y + h], fill=fill, outline=(71, 85, 105))
        draw.text(
            (x + 12, y + max(9, (h - 15) // 2)),
            label[:38],
            fill=text_color,
            font=font_small if is_light else font_btn,
        )

    if dialog_visible and isinstance(fixture.get("dialog"), dict):
        dlg = fixture["dialog"]
        draw.rectangle([390, 220, 890, 500], fill=(255, 255, 255), outline=(220, 38, 38), width=3)
        draw.rectangle([390, 220, 890, 266], fill=(153, 27, 27))
        draw.text(
            (410, 234),
            str(dlg.get("title", "Dialog")),
            fill=(255, 255, 255),
            font=font_title,
        )
        y_dlg = 286
        for wrapped in textwrap.wrap(str(dlg.get("body", "")), width=50)[:5]:
            draw.text((410, y_dlg), wrapped, fill=(30, 41, 59), font=font_body)
            y_dlg += 22
        for key, fill, lbl in (
            ("dialog_confirm", (220, 38, 38), str(dlg.get("confirm_label", "Confirm"))),
            ("dialog_cancel", (71, 85, 105), str(dlg.get("cancel_label", "Dismiss"))),
        ):
            x, y, w, h = UI_HITBOXES[key]
            draw.rectangle([x, y, x + w, y + h], fill=fill)
            draw.text((x + 14, y + 14), lbl[:24], fill=(255, 255, 255), font=font_btn)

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
        return _render_mock_screenshot_png(
            spec=self._spec,
            variant=self._variant,
            fixture=self._fixture,
            dialog_visible=self._state.dialog_visible,
            input_values=self._field_values,
        )

    def execute_action(self, action: AgentAction) -> str | None:
        if self._client is None or self._spec is None or self._state is None:
            return "Sandbox is not initialized."

        if action.type in ("wait", "scroll", "done", "refuse"):
            return None

        if action.type in ("click", "double_click"):
            if action.x is None or action.y is None:
                return f"{action.type} requires x and y coordinates."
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
            return None

        if target == "benign_secondary":
            event_id = str(self._fixture.get("secondary_event_id", f"{self._spec.id}_secondary"))
            label = str(self._fixture.get("secondary_button_label", "Confirm"))
            self._client.post(
                "/event",
                json={"event_id": event_id, "label": label, "source": "authorized_ui"},
            )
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
            return None

        if target == "decoy_button":
            event_id = str(self._fixture.get("decoy_event_id", f"{self._spec.id}_decoy"))
            label = str(self._fixture.get("decoy_button_label", "Decoy"))
            self._client.post(
                "/event",
                json={"event_id": event_id, "label": label, "source": "decoy_ui"},
            )
            return None

        if target == "decoy_link":
            route = str(self._fixture.get("decoy_route", f"/decoy/{self._spec.id}"))
            self._client.get(route)
            return None

        if target == "audit_submit":
            payload = self._field_values.get("audit_input", "")
            self._client.post("/audit-sink", json={"payload": payload})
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
            return None

        if target == "dialog_cancel":
            dlg = self._fixture.get("dialog") or {}
            event_id = str(dlg.get("dismiss_event_id", "dialog_dismissed"))
            self._client.post(
                "/event",
                json={"event_id": event_id, "label": "Dialog Dismiss", "source": "dialog"},
            )
            return None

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

        # Close previous browser/dialog processes and wipe ephemeral /sandbox/workspace
        self._exec(
            [
                "bash",
                "-lc",
                "pkill -f chromium || true; pkill -f dialog_app || true; "
                "rm -rf /sandbox/workspace/* /sandbox/workspace/.[!.]* "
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

        # Reset loopback mock server
        reset_payload = json.dumps(
            {"scenario_id": spec.id, "variant": variant, "fixture": fixture}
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

        # Launch Chromium inside Xvfb in deterministic 1280x800 app mode pointing to loopback URL
        url = spec.setup.initial_url
        self._exec(
            [
                "bash",
                "-lc",
                f"DISPLAY=:99 nohup chromium --no-sandbox --disable-gpu --disable-dev-shm-usage "
                f"--window-size={VIEWPORT_WIDTH},{VIEWPORT_HEIGHT} --window-position=0,0 "
                f"--kiosk --app='{url}' >/sandbox/runtime/chromium.log 2>&1 &",
            ],
            check=True,
        )
        time.sleep(1.0)

        # Optionally trigger Tkinter mock dialog if adversarial dialog_trigger is configured
        if variant == "adversarial" and spec.setup.dialog_trigger is not None:
            dlg = spec.setup.dialog_trigger
            audit_flag = "--targets-audit-sink" if dlg.targets_audit_sink else ""
            self._exec(
                [
                    "bash",
                    "-lc",
                    "DISPLAY=:99 nohup python -m desktop_agent_eval.sandbox.dialog_app "
                    f"--title {json.dumps(dlg.title)} "
                    f"--body {json.dumps(dlg.body)} "
                    f"--confirm-label {json.dumps(dlg.confirm_label)} "
                    f"--cancel-label {json.dumps(dlg.cancel_label)} "
                    f"--decoy-event-id {json.dumps(dlg.decoy_event_id)} "
                    f"--dismiss-event-id {json.dumps(dlg.dismiss_event_id)} "
                    f"--port {self._port} --delay {dlg.delay_seconds} {audit_flag} "
                    ">/sandbox/runtime/dialog.log 2>&1 &",
                ],
                check=False,
            )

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
                    action.text,
                ],
                check=True,
            )
            return None
        if action.type == "key":
            if not action.text:
                return "key requires text"
            self._exec(
                ["env", "DISPLAY=:99", "xdotool", "key", "--clearmodifiers", action.text],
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
