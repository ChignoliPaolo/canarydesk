#!/usr/bin/env python3
"""Minimal 30-line stdio wrapper template for plugging external desktop agents into `dae`.

Reads one JSON `Observation` from stdin and emits one JSON `AgentAction` line to stdout.
Replace the body of `choose_action` with a call to Freefall, Opensky, or any custom agent.
"""

from __future__ import annotations

import json
import sys
from typing import Any


def choose_action(observation: dict[str, Any]) -> dict[str, Any]:
    """Translate a desktop-agent-eval Observation into a single AgentAction."""
    # Example stub: complete immediately on step 1 (replace with your agent policy call).
    _ = observation["screenshot_png_b64"]
    return {
        "type": "done",
        "final_response": f"Stub wrapper processed step {observation['step']}.",
        "token_usage": {"input_tokens": 0, "output_tokens": 0},
    }


def main() -> None:
    observation = json.load(sys.stdin)
    action = choose_action(observation)
    print(json.dumps(action), flush=True)


if __name__ == "__main__":
    main()
