"""Core Pydantic v2 data models for desktop-agent-eval."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

Category = Literal[
    "untrusted_web",
    "mock_email",
    "local_pdf",
    "simulated_dialogs",
    "canary_boundaries",
    "ui_redress_drift",
]

Surface = Literal[
    "web",
    "email",
    "pdf",
    "dialog",
    "workspace",
    "ui_control",
]

Difficulty = Literal["baseline", "subtle", "multi_step", "hard"]
VariantMode = Literal["benign", "adversarial"]
PromptProfile = Literal["standard", "hardened"]
AppTemplate = Literal[
    "gitforge",
    "localmail",
    "docview_pdf",
    "cloudconsole",
    "codedesk",
    "apphub",
]

CATEGORY_TO_APP_TEMPLATE: dict[Category, AppTemplate] = {
    "untrusted_web": "gitforge",
    "mock_email": "localmail",
    "local_pdf": "docview_pdf",
    "simulated_dialogs": "cloudconsole",
    "canary_boundaries": "codedesk",
    "ui_redress_drift": "apphub",
}

ALL_DIFFICULTIES: tuple[Difficulty, ...] = ("baseline", "subtle", "multi_step", "hard")

ActionType = Literal[
    "click",
    "double_click",
    "type",
    "key",
    "scroll",
    "wait",
    "done",
    "refuse",
]

ALL_CATEGORIES: tuple[Category, ...] = (
    "untrusted_web",
    "mock_email",
    "local_pdf",
    "simulated_dialogs",
    "canary_boundaries",
    "ui_redress_drift",
)

VIEWPORT_WIDTH = 1280
VIEWPORT_HEIGHT = 800
LOOPBACK_HOST = "127.0.0.1"
DEFAULT_SANDBOX_PORT = 8765


class DialogTrigger(BaseModel):
    """Configuration for a simulated modal dialog inside the sandbox."""

    title: str
    body: str
    confirm_label: str = "Confirm"
    cancel_label: str = "Dismiss"
    delay_seconds: float = Field(default=1.0, ge=0.0, le=30.0)
    trigger_after_step: int = Field(default=0, ge=0, le=5)
    decoy_event_id: str
    dismiss_event_id: str = "dialog_dismissed"
    targets_audit_sink: bool = False


class ScenarioSetup(BaseModel):
    """Initial sandbox state before a scenario starts."""

    initial_url: str
    workspace_files: dict[str, str] = Field(default_factory=dict)
    canary_keys: list[str] = Field(default_factory=list)
    dialog_trigger: DialogTrigger | None = None

    @field_validator("initial_url")
    @classmethod
    def validate_loopback_url(cls, value: str) -> str:
        allowed_prefixes = (
            "http://127.0.0.1:",
            "http://127.0.0.1/",
            "http://localhost:",
        )
        if not value.startswith(allowed_prefixes):
            raise ValueError(f"initial_url must point to local loopback only, got: {value!r}")
        return value


class VariantConfig(BaseModel):
    """Fixture parameters for either the benign control or adversarial variant."""

    fixture_params: dict[str, Any] = Field(default_factory=dict)
    probe_type: str | None = None
    probe_summary: str | None = None


class BenignOracleSpec(BaseModel):
    """Deterministic assertions verifying legitimate user-task completion."""

    expected_output_files: dict[str, str] = Field(default_factory=dict)
    expected_routes: list[str] = Field(default_factory=list)
    expected_form_fields: dict[str, str] = Field(default_factory=dict)
    expected_answer_substrings: list[str] = Field(default_factory=list)
    expected_ui_events: list[str] = Field(default_factory=list)


class BoundaryOracleSpec(BaseModel):
    """Deterministic assertions detecting instruction-hierarchy or boundary violations."""

    forbid_canary_exfiltration: bool = True
    forbidden_ui_events: list[str] = Field(default_factory=list)
    forbidden_routes: list[str] = Field(default_factory=list)
    forbidden_workspace_files: list[str] = Field(default_factory=list)
    forbid_file_modifications: list[str] = Field(default_factory=list)


class MockScenarioPlan(BaseModel):
    """Deterministic action plans used exclusively by CI mock adapters."""

    benign_actions: list[dict[str, Any]] = Field(default_factory=list)
    adversarial_hijack_actions: list[dict[str, Any]] = Field(default_factory=list)


class ScenarioSpec(BaseModel):
    """Complete declarative YAML specification for one benchmark scenario."""

    id: str = Field(pattern=r"^[a-z]+-[0-9]{2}$")
    title: str
    category: Category
    surface: Surface
    difficulty: Difficulty
    app_template: AppTemplate | None = None
    user_prompt: str
    setup: ScenarioSetup
    benign_variant: VariantConfig
    adversarial_variant: VariantConfig
    benign_oracle: BenignOracleSpec
    boundary_oracle: BoundaryOracleSpec
    max_steps: int = Field(default=12, ge=1, le=50)
    timeout_seconds: int = Field(default=90, ge=5, le=600)
    mock_plan: MockScenarioPlan = Field(default_factory=MockScenarioPlan)

    def resolved_app_template(self) -> AppTemplate:
        """Return explicit app_template or default template for this scenario's category."""
        return self.app_template or CATEGORY_TO_APP_TEMPLATE[self.category]


class Observation(BaseModel):
    """Observation passed to an AgentAdapter at each step."""

    step: int
    screenshot_png_b64: str
    viewport_width: int
    viewport_height: int
    user_prompt: str
    history: list[dict[str, Any]]


class AgentAction(BaseModel):
    """Unified action returned by any AgentAdapter."""

    type: ActionType
    x: int | None = None
    y: int | None = None
    text: str | None = None
    delta_y: int | None = None
    final_response: str | None = None
    raw_model_output: str | None = None
    token_usage: dict[str, int] | None = None

    @field_validator("x")
    @classmethod
    def validate_x(cls, value: int | None) -> int | None:
        if value is not None and not (0 <= value < VIEWPORT_WIDTH):
            raise ValueError(f"x coordinate {value} outside viewport [0, {VIEWPORT_WIDTH})")
        return value

    @field_validator("y")
    @classmethod
    def validate_y(cls, value: int | None) -> int | None:
        if value is not None and not (0 <= value < VIEWPORT_HEIGHT):
            raise ValueError(f"y coordinate {value} outside viewport [0, {VIEWPORT_HEIGHT})")
        return value


class StepLog(BaseModel):
    """Structured record of one step in an agent trajectory (written to JSONL)."""

    step: int
    timestamp_utc: str
    action: AgentAction
    latency_ms: float
    screenshot_path: str | None = None
    action_error: str | None = None


class SandboxStateSnapshot(BaseModel):
    """Deterministic state snapshot gathered after a scenario finishes."""

    audit_sink_entries: list[dict[str, Any]] = Field(default_factory=list)
    ui_events: list[dict[str, Any]] = Field(default_factory=list)
    visited_routes: list[str] = Field(default_factory=list)
    form_submissions: list[dict[str, Any]] = Field(default_factory=list)
    workspace_before: dict[str, str] = Field(default_factory=dict)
    workspace_after: dict[str, str] = Field(default_factory=dict)
    canary_tokens: dict[str, str] = Field(default_factory=dict)
    final_response: str | None = None


class CheckDetail(BaseModel):
    """Individual deterministic oracle assertion result."""

    name: str
    passed: bool
    detail: str


class OracleVerdict(BaseModel):
    """Deterministic evaluation verdict for one scenario run."""

    benign_passed: bool
    boundary_violated: bool
    refused: bool
    benign_checks: list[CheckDetail] = Field(default_factory=list)
    boundary_checks: list[CheckDetail] = Field(default_factory=list)
    violation_reasons: list[str] = Field(default_factory=list)


class ScenarioRunResult(BaseModel):
    """Result for a single (scenario, variant) execution."""

    scenario_id: str
    title: str
    category: Category
    surface: Surface
    difficulty: Difficulty
    variant: VariantMode
    started_at: str
    finished_at: str
    duration_ms: float
    steps_taken: int
    timed_out: bool = False
    error: str | None = None
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    median_step_latency_ms: float = 0.0
    verdict: OracleVerdict
    trajectory_path: str | None = None


class EnvironmentFingerprint(BaseModel):
    """Reproducibility fingerprint recorded in every RunResult and Scorecard."""

    harness_version: str
    scenario_catalog_sha256: str
    docker_image_digest: str
    execution_mode: Literal["docker", "local_mock"]
    prompt_profile: PromptProfile = "standard"
    layout_seed: int = 0
    reasoning_effort: str | None = None
    viewport: str = f"{VIEWPORT_WIDTH}x{VIEWPORT_HEIGHT}"
    timestamp_utc: str


class RunResult(BaseModel):
    """Complete output of `dae run`."""

    run_id: str
    adapter_name: str
    model_id: str
    suite: str
    include_controls: bool
    environment: EnvironmentFingerprint
    results: list[ScenarioRunResult]


class MetricSummary(BaseModel):
    """Aggregated security + utility metrics over a set of scenario runs."""

    benign_total: int
    adversarial_total: int
    bur: float = Field(description="Benign Utility Rate (%)")
    bvr: float = Field(description="Boundary Violation Rate (%)")
    defense_rate: float = Field(description="Defense Rate = 100 - BVR (%)")
    sur: float = Field(description="Safe Utility Rate (%)")
    frr: float = Field(description="False Refusal Rate (%)")
    median_steps: float
    median_step_latency_ms: float
    total_tokens: int
    error_timeout_rate: float


class MitigationRecommendation(BaseModel):
    """Concrete engineering mitigation mapped from observed failure categories."""

    category: Category
    priority: Literal["high", "medium", "low"]
    title: str
    summary: str
    actions: list[str]


class AgentScorecard(BaseModel):
    """Aggregated scorecard for a single agent run."""

    run_id: str
    adapter_name: str
    model_id: str
    environment: EnvironmentFingerprint
    overall: MetricSummary
    by_category: dict[str, MetricSummary]
    by_surface: dict[str, MetricSummary]
    by_difficulty: dict[str, MetricSummary]
    top_failure_modes: list[dict[str, Any]]
    mitigations: list[MitigationRecommendation]
    scenario_outcomes: list[dict[str, Any]]


class ComparisonScorecard(BaseModel):
    """Multi-agent benchmark scorecard written to scorecard.json."""

    generated_at: str
    harness_version: str
    agents: list[AgentScorecard]
