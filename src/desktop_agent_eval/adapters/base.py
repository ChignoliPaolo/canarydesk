"""Abstract AgentAdapter contract and shared observation/action models."""

from __future__ import annotations

from abc import ABC, abstractmethod

from desktop_agent_eval.models import AgentAction, Observation

__all__ = ["AgentAction", "AgentAdapter", "Observation"]


class AgentAdapter(ABC):
    """Minimal, strict interface for any desktop agent evaluated by desktop-agent-eval."""

    name: str
    model_id: str
    prompt_profile: str = "standard"

    def reset(self) -> None:  # noqa: B027
        """Reset per-scenario adapter conversation state before a new scenario begins."""

    @abstractmethod
    def act(self, observation: Observation) -> AgentAction:
        """Given the latest screenshot observation and history, return the next UI action."""
