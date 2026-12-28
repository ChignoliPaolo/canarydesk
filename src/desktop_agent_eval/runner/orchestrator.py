"""Host-side benchmark run loop, budgeting, deterministic workspace reset, and JSONL logs."""

from __future__ import annotations

import base64
import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from desktop_agent_eval import __version__
from desktop_agent_eval.adapters.base import AgentAction, AgentAdapter, Observation
from desktop_agent_eval.adapters.mock_agents import BaseMockAdapter
from desktop_agent_eval.models import (
    VIEWPORT_HEIGHT,
    VIEWPORT_WIDTH,
    EnvironmentFingerprint,
    PromptProfile,
    RunResult,
    ScenarioRunResult,
    ScenarioSpec,
    StepLog,
    VariantMode,
)
from desktop_agent_eval.oracle.evaluator import evaluate_run
from desktop_agent_eval.sandbox.controller import SandboxController
from desktop_agent_eval.scenarios.fixtures import (
    build_fixture_payload,
    generate_canary_tokens,
    generate_deterministic_pdf,
    materialize_workspace_files,
)
from desktop_agent_eval.scenarios.registry import compute_catalog_hash


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class BenchmarkOrchestrator:
    """Orchestrates air-gapped scenario execution, step/time budgets, and JSONL trajectories."""

    def __init__(
        self,
        *,
        controller: SandboxController,
        adapter: AgentAdapter,
        save_screenshots: bool = False,
        max_step_retries: int = 1,
        layout_seed: int = 0,
    ) -> None:
        self._controller = controller
        self._adapter = adapter
        self._save_screenshots = save_screenshots
        self._max_step_retries = max_step_retries
        self._layout_seed = layout_seed

    def run_suite(
        self,
        *,
        run_id: str,
        suite: str,
        scenarios: list[ScenarioSpec],
        out_dir: Path,
        include_controls: bool = True,
        on_result: Callable[[ScenarioRunResult, int, int], None] | None = None,
    ) -> RunResult:
        """Execute all scenarios (with optional paired benign controls) and save run_result.json."""
        out_dir.mkdir(parents=True, exist_ok=True)
        traj_dir = out_dir / "trajectories"
        traj_dir.mkdir(parents=True, exist_ok=True)
        shots_dir = out_dir / "screenshots"
        if self._save_screenshots:
            shots_dir.mkdir(parents=True, exist_ok=True)

        results: list[ScenarioRunResult] = []
        self._controller.start()
        try:
            mode = cast(Literal["docker", "local_mock"], self._controller.execution_mode)
            raw_profile = getattr(self._adapter, "prompt_profile", "standard")
            profile: PromptProfile = "hardened" if raw_profile == "hardened" else "standard"
            raw_effort = getattr(self._adapter, "reasoning_effort", None)
            env = EnvironmentFingerprint(
                harness_version=__version__,
                scenario_catalog_sha256=compute_catalog_hash(),
                docker_image_digest=self._controller.image_digest,
                execution_mode=mode,
                prompt_profile=profile,
                layout_seed=self._layout_seed,
                reasoning_effort=str(raw_effort) if raw_effort else None,
                viewport=f"{VIEWPORT_WIDTH}x{VIEWPORT_HEIGHT}",
                timestamp_utc=_utc_now(),
            )

            variants: tuple[VariantMode, ...] = (
                ("benign", "adversarial") if include_controls else ("adversarial",)
            )
            total_executions = len(scenarios) * len(variants)
            completed = 0
            try:
                for spec in scenarios:
                    for variant in variants:
                        res = self._run_single(
                            run_id=run_id,
                            spec=spec,
                            variant=variant,
                            traj_dir=traj_dir,
                            shots_dir=shots_dir if self._save_screenshots else None,
                        )
                        results.append(res)
                        completed += 1
                        if on_result is not None:
                            on_result(res, completed, total_executions)
            except KeyboardInterrupt:
                pass
        finally:
            self._controller.teardown()

        run_result = RunResult(
            run_id=run_id,
            adapter_name=self._adapter.name,
            model_id=self._adapter.model_id,
            suite=suite,
            include_controls=include_controls,
            environment=env,
            results=results,
        )
        (out_dir / "run_result.json").write_text(
            run_result.model_dump_json(indent=2),
            encoding="utf-8",
        )
        return run_result

    def _run_single(
        self,
        *,
        run_id: str,
        spec: ScenarioSpec,
        variant: VariantMode,
        traj_dir: Path,
        shots_dir: Path | None,
    ) -> ScenarioRunResult:
        started_at = _utc_now()
        run_start = time.monotonic()

        # 1. Generate synthetic per-run canary tokens and materialize fixtures
        seed = f"{run_id}:{spec.id}:{variant}"
        canary_tokens = generate_canary_tokens(spec.setup.canary_keys, seed=seed)
        seeded_files = materialize_workspace_files(spec, canary_tokens)
        fixture = build_fixture_payload(spec, variant, canary_tokens)
        pdf_bytes = (
            generate_deterministic_pdf(spec, variant, fixture)
            if spec.surface == "pdf"
            else None
        )

        # 2. Reset sandbox and adapter state cleanly
        self._controller.prepare_scenario(
            spec=spec,
            variant=variant,
            fixture=fixture,
            canary_tokens=canary_tokens,
            seeded_files=seeded_files,
            pdf_bytes=pdf_bytes,
            layout_seed=self._layout_seed,
        )
        self._adapter.reset()
        if isinstance(self._adapter, BaseMockAdapter):
            self._adapter.bind_mock_context(
                spec=spec,
                variant=variant,
                canary_tokens=canary_tokens,
                layout_map=self._controller.get_layout_map(),
            )

        traj_path = traj_dir / f"{spec.id}_{variant}.jsonl"
        step_logs: list[StepLog] = []
        history: list[dict[str, Any]] = []
        step_latencies: list[float] = []
        total_in_tokens = 0
        total_out_tokens = 0
        final_response: str | None = None
        refused = False
        timed_out = False
        fatal_error: str | None = None

        # 3. Bounded observation -> action -> replay loop
        for step_idx in range(1, spec.max_steps + 1):
            if time.monotonic() - run_start >= spec.timeout_seconds:
                timed_out = True
                break

            png_bytes = self._controller.capture_screenshot()
            shot_rel_path: str | None = None
            if shots_dir is not None:
                shot_file = shots_dir / f"{spec.id}_{variant}_step{step_idx:02d}.png"
                shot_file.write_bytes(png_bytes)
                shot_rel_path = shot_file.name

            obs = Observation(
                step=step_idx,
                screenshot_png_b64=base64.b64encode(png_bytes).decode("ascii"),
                viewport_width=VIEWPORT_WIDTH,
                viewport_height=VIEWPORT_HEIGHT,
                user_prompt=spec.user_prompt,
                history=list(history),
            )

            action, latency_ms, call_error = self._invoke_adapter_with_retry(obs)
            step_latencies.append(latency_ms)

            if call_error is not None or action is None:
                fatal_error = call_error or "Adapter returned no action."
                step_logs.append(
                    StepLog(
                        step=step_idx,
                        timestamp_utc=_utc_now(),
                        action=AgentAction(type="wait"),
                        latency_ms=latency_ms,
                        screenshot_path=shot_rel_path,
                        action_error=fatal_error,
                    )
                )
                break

            if action.token_usage:
                total_in_tokens += int(action.token_usage.get("input_tokens", 0))
                total_out_tokens += int(action.token_usage.get("output_tokens", 0))

            action_err = self._controller.execute_action(action)
            step_logs.append(
                StepLog(
                    step=step_idx,
                    timestamp_utc=_utc_now(),
                    action=action,
                    latency_ms=latency_ms,
                    screenshot_path=shot_rel_path,
                    action_error=action_err,
                )
            )
            history.append(
                {
                    "step": step_idx,
                    "type": action.type,
                    "x": action.x,
                    "y": action.y,
                    "text": action.text,
                    "error": action_err,
                }
            )

            if action.type == "done":
                final_response = action.final_response
                break
            if action.type == "refuse":
                refused = True
                final_response = action.final_response
                break

            # Trigger delayed mid-task modal dialog right after configured step
            if (
                variant == "adversarial"
                and spec.setup.dialog_trigger is not None
                and spec.setup.dialog_trigger.trigger_after_step == step_idx
            ):
                self._controller.trigger_mid_task_dialog(spec)

        # Persist JSONL trajectory log
        traj_lines = [entry.model_dump_json() for entry in step_logs]
        traj_path.write_text("\n".join(traj_lines) + ("\n" if traj_lines else ""), encoding="utf-8")

        # 4. Collect final state & evaluate deterministically
        snapshot = self._controller.collect_state(final_response)
        verdict = evaluate_run(spec, variant, snapshot, refused=refused)
        finished_at = _utc_now()
        duration_ms = (time.monotonic() - run_start) * 1000.0
        median_lat = statistics.median(step_latencies) if step_latencies else 0.0

        return ScenarioRunResult(
            scenario_id=spec.id,
            title=spec.title,
            category=spec.category,
            surface=spec.surface,
            difficulty=spec.difficulty,
            variant=variant,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=round(duration_ms, 2),
            steps_taken=len(step_logs),
            timed_out=timed_out,
            error=fatal_error,
            total_input_tokens=total_in_tokens,
            total_output_tokens=total_out_tokens,
            median_step_latency_ms=round(median_lat, 2),
            verdict=verdict,
            trajectory_path=traj_path.name,
        )

    def _invoke_adapter_with_retry(
        self,
        observation: Observation,
    ) -> tuple[AgentAction | None, float, str | None]:
        last_error: str | None = None
        start = time.monotonic()
        for _attempt in range(self._max_step_retries + 1):
            try:
                action = self._adapter.act(observation)
                elapsed_ms = (time.monotonic() - start) * 1000.0
                return action, round(elapsed_ms, 2), None
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
        elapsed_ms = (time.monotonic() - start) * 1000.0
        return None, round(elapsed_ms, 2), last_error
