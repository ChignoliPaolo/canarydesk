"""Air-gapped sandbox runtime components (Docker controller, loopback server, dialog app)."""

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
    "hitbox_center",
]
