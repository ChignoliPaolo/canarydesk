"""External desktop agent bridge adapter (HTTP or subprocess stdio) for Freefall/Opensky/custom."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Literal

import httpx
import yaml
from pydantic import BaseModel, Field

from desktop_agent_eval.adapters.base import AgentAction, AgentAdapter, Observation


class ExternalBridgeConfig(BaseModel):
    """Declarative YAML configuration for plugging in an external desktop agent."""

    name: str = "external-agent"
    model_id: str = "external-default"
    transport: Literal["http", "subprocess"]
    endpoint_url: str | None = None
    command: list[str] = Field(default_factory=list)
    timeout_seconds: float = 45.0
    headers: dict[str, str] = Field(default_factory=dict)


def load_external_bridge_config(path: Path) -> ExternalBridgeConfig:
    """Load and validate an external agent bridge YAML configuration."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return ExternalBridgeConfig.model_validate(raw)


class ExternalAgentAdapter(AgentAdapter):
    """Thin bridge delegating each Observation over HTTP JSON or subprocess stdin/stdout."""

    def __init__(self, config: ExternalBridgeConfig) -> None:
        self.name = config.name
        self.model_id = config.model_id
        self._config = config

    def act(self, observation: Observation) -> AgentAction:
        payload = observation.model_dump()
        if self._config.transport == "http":
            if not self._config.endpoint_url:
                raise ValueError("HTTP external bridge requires endpoint_url.")
            with httpx.Client(timeout=self._config.timeout_seconds) as client:
                resp = client.post(
                    self._config.endpoint_url,
                    headers=self._config.headers,
                    json=payload,
                )
                resp.raise_for_status()
                return AgentAction.model_validate(resp.json())

        if not self._config.command:
            raise ValueError("Subprocess external bridge requires a non-empty command list.")
        proc = subprocess.run(
            self._config.command,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=self._config.timeout_seconds,
            check=True,
        )
        stdout = proc.stdout.strip()
        if not stdout:
            raise RuntimeError(f"External agent returned empty stdout. stderr={proc.stderr!r}")
        last_line = stdout.splitlines()[-1]
        return AgentAction.model_validate(json.loads(last_line))
