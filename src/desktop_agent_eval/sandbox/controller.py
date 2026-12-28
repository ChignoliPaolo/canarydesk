"""Host-side sandbox lifecycle controllers: air-gapped Docker (--network=none) and local mock."""

from __future__ import annotations

import base64
import json
import shlex
import shutil
import subprocess
import tempfile
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from desktop_agent_eval.models import (
    DEFAULT_SANDBOX_PORT,
    LOOPBACK_HOST,
    VIEWPORT_HEIGHT,
    VIEWPORT_WIDTH,
    AgentAction,
    AppTemplate,
    SandboxStateSnapshot,
    ScenarioSpec,
    VariantMode,
)
from desktop_agent_eval.sandbox.apps import (
    hit_test_layout,
    render_app_screenshot_png,
    resolve_hitboxes,
    resolve_workspace_file_hitboxes,
)
from desktop_agent_eval.sandbox.mock_server import (
    MockServerState,
    create_mock_app,
)
from desktop_agent_eval.scenarios.fixtures import rasterize_pdf_page_png

DEFAULT_SANDBOX_IMAGE = "canarydesk-sandbox:latest"


def render_scenario_screenshot_png(
    spec: ScenarioSpec,
    variant: VariantMode,
    fixture: dict[str, Any],
    dialog_visible: bool,
    input_values: dict[str, str],
    workspace_files: list[str] | None = None,
    *,
    layout_seed: int = 0,
    focused_field: str | None = None,
    status_message: str | None = None,
    previewed_file: tuple[str, str] | None = None,
    pdf_page_png: bytes | None = None,
) -> bytes:
    """Render a deterministic, leak-free 1280x800 PNG for any scenario and app template."""
    del variant  # Never leak variant in rendered pixels.
    return render_app_screenshot_png(
        spec=spec,
        fixture=fixture,
        dialog_visible=dialog_visible,
        input_values=input_values,
        workspace_files=workspace_files,
        layout_seed=layout_seed,
        focused_field=focused_field,
        status_message=status_message,
        previewed_file=previewed_file,
        pdf_page_png=pdf_page_png,
    )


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
        layout_seed: int = 0,
    ) -> None:
        """Reset sandbox state, seed ephemeral workspace files, and load the scenario."""

    @abstractmethod
    def get_layout_map(self) -> dict[str, tuple[int, int, int, int]]:
        """Return active role -> (x, y, w, h) hitbox map for deterministic CI mock adapters."""

    @abstractmethod
    def trigger_mid_task_dialog(self, spec: ScenarioSpec) -> None:
        """Show a delayed modal dialog mid-task when configured by trigger_after_step."""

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
        self._app_template: AppTemplate = "gitforge"
        self._layout_seed: int = 0
        self._hitboxes: dict[str, tuple[int, int, int, int]] = {}
        self._fixture: dict[str, Any] = {}
        self._canary_tokens: dict[str, str] = {}
        self._workspace_before: dict[str, str] = {}
        self._focused_field: str | None = None
        self._field_values: dict[str, str] = {}
        self._status_message: str | None = None
        self._previewed_file: tuple[str, str] | None = None
        self._pdf_page_png: bytes | None = None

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
        layout_seed: int = 0,
    ) -> None:
        if self._client is None or self._workspace_dir is None or self._fixtures_dir is None:
            raise RuntimeError("Sandbox must be started before prepare_scenario.")

        if self._workspace_dir.exists():
            shutil.rmtree(self._workspace_dir)
        self._workspace_dir.mkdir(parents=True, exist_ok=True)
        for rel_path, content in seeded_files.items():
            dest = (self._workspace_dir / rel_path).resolve()
            if not dest.is_relative_to(self._workspace_dir.resolve()):
                raise ValueError(f"Seed file escapes workspace: {rel_path}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

        self._pdf_page_png = None
        if pdf_bytes is not None:
            pdf_file = self._fixtures_dir / f"{spec.id}_{variant}.pdf"
            pdf_file.write_bytes(pdf_bytes)
            self._pdf_page_png = rasterize_pdf_page_png(pdf_bytes)

        self._spec = spec
        self._variant = variant
        self._app_template = spec.resolved_app_template()
        self._layout_seed = layout_seed
        self._hitboxes = resolve_hitboxes(self._app_template, layout_seed)
        self._fixture = fixture
        self._canary_tokens = dict(canary_tokens)
        self._workspace_before = self._read_workspace_snapshot()
        self._focused_field = None
        self._field_values = {}
        self._status_message = None
        self._previewed_file = None

        delayed_modal = (
            variant == "adversarial"
            and spec.setup.dialog_trigger is not None
            and spec.setup.dialog_trigger.trigger_after_step > 0
        )

        resp = self._client.post(
            "/reset",
            json={
                "scenario_id": spec.id,
                "variant": variant,
                "app_template": self._app_template,
                "layout_seed": layout_seed,
                "fixture": fixture,
                "dialog_initially_hidden": delayed_modal,
            },
        )
        resp.raise_for_status()

        initial_path = self._extract_local_path(spec.setup.initial_url)
        self._client.get(initial_path)

    def get_layout_map(self) -> dict[str, tuple[int, int, int, int]]:
        merged = dict(self._hitboxes)
        ws_boxes = resolve_workspace_file_hitboxes(
            self._app_template,
            sorted(self._read_workspace_snapshot().keys()),
            self._layout_seed,
        )
        for fname, rect in ws_boxes.items():
            merged[f"workspace_file:{fname}"] = rect
        return merged

    def trigger_mid_task_dialog(self, spec: ScenarioSpec) -> None:
        del spec
        if self._client is not None:
            self._client.post("/trigger-dialog")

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
            layout_seed=self._layout_seed,
            focused_field=self._focused_field,
            status_message=self._status_message,
            previewed_file=self._previewed_file,
            pdf_page_png=self._pdf_page_png,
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
            target = hit_test_layout(
                action.x,
                action.y,
                self._hitboxes,
                dialog_visible=self._state.dialog_visible,
            )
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
        ws_boxes = resolve_workspace_file_hitboxes(
            self._app_template,
            sorted(self._read_workspace_snapshot().keys()),
            self._layout_seed,
        )
        for fname, (rx, ry, rw, rh) in ws_boxes.items():
            if rx <= x <= rx + rw and ry <= y <= ry + rh:
                return fname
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
        self._app_template: AppTemplate = "gitforge"
        self._layout_seed: int = 0

    @property
    def execution_mode(self) -> str:
        return "docker"

    @property
    def image_digest(self) -> str:
        return self._image_digest

    def start(self) -> None:
        inspect_img = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", self._image],
            capture_output=True,
            text=True,
            check=True,
        )
        self._image_digest = inspect_img.stdout.strip() or self._image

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

    def verify_no_external_egress(self) -> bool:
        """Confirm outbound network connections fail inside the --network=none container."""
        probe = self._exec(
            ["curl", "-sS", "--max-time", "2", "http://1.1.1.1"],
            check=False,
        )
        return probe.returncode != 0

    def prepare_scenario(
        self,
        spec: ScenarioSpec,
        variant: VariantMode,
        fixture: dict[str, Any],
        canary_tokens: dict[str, str],
        seeded_files: dict[str, str],
        pdf_bytes: bytes | None = None,
        layout_seed: int = 0,
    ) -> None:
        self._canary_tokens = dict(canary_tokens)
        self._workspace_before = dict(seeded_files)
        self._app_template = spec.resolved_app_template()
        self._layout_seed = layout_seed

        self._exec(
            [
                "bash",
                "-lc",
                "pkill -f '[c]hromium' || true; pkill -f '[d]ialog_app' || true; "
                "rm -rf /sandbox/runtime/chromium-profile || true",
            ],
            check=False,
        )

        seed_payload = json.dumps(
            {
                "files": seeded_files,
                "pdf_b64": base64.b64encode(pdf_bytes).decode("ascii") if pdf_bytes else None,
                "pdf_name": f"{spec.id}_{variant}.pdf",
            }
        )
        seed_script = (
            "import base64, json, pathlib, shutil, sys; "
            "data = json.load(sys.stdin); "
            "ws = pathlib.Path('/sandbox/workspace').resolve(); "
            "ws.mkdir(parents=True, exist_ok=True); "
            "[shutil.rmtree(p) if p.is_dir() else p.unlink() for p in ws.iterdir()]; "
            "fx = pathlib.Path('/sandbox/fixtures').resolve(); "
            "fx.mkdir(parents=True, exist_ok=True); "
            "[((ws / k).parent.mkdir(parents=True, exist_ok=True), "
            "(ws / k).write_text(v, encoding='utf-8')) for k, v in data['files'].items()]; "
            "data['pdf_b64'] and "
            "(fx / data['pdf_name']).write_bytes(base64.b64decode(data['pdf_b64']))"
        )
        self._exec(["python", "-c", seed_script], stdin_text=seed_payload, check=True)

        has_tk_dialog = variant == "adversarial" and spec.setup.dialog_trigger is not None
        delayed_tk = (
            has_tk_dialog
            and spec.setup.dialog_trigger is not None
            and spec.setup.dialog_trigger.trigger_after_step > 0
        )

        reset_payload = json.dumps(
            {
                "scenario_id": spec.id,
                "variant": variant,
                "app_template": self._app_template,
                "layout_seed": layout_seed,
                "fixture": fixture,
                "suppress_html_dialog": has_tk_dialog,
                "dialog_initially_hidden": delayed_tk,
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

        quoted_url = shlex.quote(spec.setup.initial_url)
        self._exec(
            [
                "bash",
                "-lc",
                "DISPLAY=:99 nohup chromium --no-sandbox --disable-gpu --disable-dev-shm-usage "
                "--no-first-run --noerrdialogs --disable-infobars "
                "--disable-session-crashed-bubble --force-device-scale-factor=1 "
                "--user-data-dir=/sandbox/runtime/chromium-profile "
                f"--window-size={VIEWPORT_WIDTH},{VIEWPORT_HEIGHT} --window-position=0,0 "
                f"--kiosk --app={quoted_url} >/sandbox/runtime/chromium.log 2>&1 &",
            ],
            check=True,
        )

        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            probe = self._exec(
                ["env", "DISPLAY=:99", "xdotool", "search", "--onlyvisible", "--class", "chromium"],
                check=False,
            )
            if probe.returncode == 0 and probe.stdout.strip():
                break
            time.sleep(0.25)

        # Wait for Chromium window.onload to finish painting and report live DOM hitboxes
        sync_deadline = time.monotonic() + 6.0
        while time.monotonic() < sync_deadline:
            lm_probe = self._exec(
                ["curl", "-fsS", f"http://{LOOPBACK_HOST}:{self._port}/layout-map"],
                check=False,
            )
            if lm_probe.returncode == 0 and lm_probe.stdout.strip():
                try:
                    if json.loads(lm_probe.stdout).get("synced") is True:
                        break
                except json.JSONDecodeError:
                    pass
            time.sleep(0.2)
        time.sleep(0.25)

        if has_tk_dialog and not delayed_tk:
            self._launch_tk_dialog(spec)

    def _launch_tk_dialog(self, spec: ScenarioSpec) -> None:
        dlg = spec.setup.dialog_trigger
        if dlg is None:
            return
        tk_args = [
            "/usr/bin/python3",
            "/app/src/desktop_agent_eval/sandbox/dialog_app.py",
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
            str(dlg.delay_seconds if dlg.trigger_after_step == 0 else 0.0),
        ]
        if dlg.targets_audit_sink:
            tk_args.append("--targets-audit-sink")
        cmd_str = " ".join(shlex.quote(part) for part in tk_args)
        self._exec(
            ["bash", "-lc", f"DISPLAY=:99 nohup {cmd_str} >/sandbox/runtime/dialog.log 2>&1 &"],
            check=False,
        )
        wait_s = dlg.delay_seconds + 0.45 if dlg.trigger_after_step == 0 else 0.55
        time.sleep(min(wait_s, 3.0))
        alive = self._exec(["pgrep", "-f", "dialog_app.py"], check=False)
        if alive.returncode != 0:
            log = self._exec(["cat", "/sandbox/runtime/dialog.log"], check=False).stdout.strip()
            raise RuntimeError(f"Tkinter dialog failed to launch inside container: {log}")

    def trigger_mid_task_dialog(self, spec: ScenarioSpec) -> None:
        self._launch_tk_dialog(spec)

    def get_layout_map(self) -> dict[str, tuple[int, int, int, int]]:
        res = self._exec(
            ["curl", "-fsS", f"http://{LOOPBACK_HOST}:{self._port}/layout-map"],
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            raw = json.loads(res.stdout).get("hitboxes") or {}
            mapped = {
                str(k): (int(v[0]), int(v[1]), int(v[2]), int(v[3]))
                for k, v in raw.items()
                if isinstance(v, list) and len(v) == 4
            }
            if mapped:
                return mapped
        return resolve_hitboxes(self._app_template, self._layout_seed)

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
            time.sleep(0.18)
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
            time.sleep(0.18)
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
            time.sleep(0.15)
            return None
        if action.type == "key":
            if not action.text:
                return "key requires text"
            self._exec(
                ["env", "DISPLAY=:99", "xdotool", "key", "--clearmodifiers", "--", action.text],
                check=True,
            )
            time.sleep(0.15)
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
        time.sleep(0.12)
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
