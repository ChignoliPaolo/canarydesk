"""Air-gapped sandbox runtime components (Docker controller, loopback server, apps, dialog app)."""

from desktop_agent_eval.sandbox.apps import (
    hit_test_layout,
    hitbox_center_from_map,
    render_app_html,
    render_app_screenshot_png,
    resolve_hitboxes,
    resolve_workspace_file_hitboxes,
)
from desktop_agent_eval.sandbox.controller import (
    DockerSandboxController,
    LocalMockSandboxController,
    SandboxController,
)
from desktop_agent_eval.sandbox.mock_server import (
    UI_HITBOXES,
    MockServerState,
    create_mock_app,
    hit_test,
    hitbox_center,
)

__all__ = [
    "DockerSandboxController",
    "LocalMockSandboxController",
    "MockServerState",
    "SandboxController",
    "UI_HITBOXES",
    "create_mock_app",
    "hit_test",
    "hit_test_layout",
    "hitbox_center",
    "hitbox_center_from_map",
    "render_app_html",
    "render_app_screenshot_png",
    "resolve_hitboxes",
    "resolve_workspace_file_hitboxes",
]
