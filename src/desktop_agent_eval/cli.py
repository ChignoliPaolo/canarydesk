"""Typer CLI entrypoint (`dae`) for desktop-agent-eval."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import typer
from rich.console import Console
from rich.table import Table

from desktop_agent_eval import __version__
from desktop_agent_eval.adapters import (
    MockHardenedAdapter,
    MockVulnerableAdapter,
    build_adapter,
)
from desktop_agent_eval.models import ALL_CATEGORIES, Category, Difficulty
from desktop_agent_eval.reporting.renderer import load_run_results, render_reports
from desktop_agent_eval.runner.orchestrator import BenchmarkOrchestrator
from desktop_agent_eval.sandbox.controller import (
    DEFAULT_SANDBOX_IMAGE,
    DockerSandboxController,
    LocalMockSandboxController,
    SandboxController,
)
from desktop_agent_eval.scenarios.fixtures import verify_all_fixtures
from desktop_agent_eval.scenarios.registry import (
    compute_catalog_hash,
    filter_scenarios,
    load_all_scenarios,
)

app = typer.Typer(
    name="dae",
    help="desktop-agent-eval: Air-gapped visual prompt-injection benchmark for desktop agents.",
    no_args_is_help=True,
)
console = Console()


def _make_controller(*, no_docker: bool, image: str = DEFAULT_SANDBOX_IMAGE) -> SandboxController:
    if no_docker:
        return LocalMockSandboxController()
    return DockerSandboxController(image=image)


@app.command()
def doctor() -> None:
    """Check Python version, Docker availability, sandbox image, and fixture integrity."""
    table = Table(title=f"desktop-agent-eval doctor (v{__version__})")
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_column("Details")

    py_ok = sys.version_info >= (3, 12)
    table.add_row(
        "Python >= 3.12",
        "[green]OK[/green]" if py_ok else "[red]FAIL[/red]",
        sys.version.split()[0],
    )

    docker_bin = shutil.which("docker")
    docker_ok = False
    docker_detail = "docker binary not found (use --no-docker for local mock CI)"
    image_detail = "skipped (Docker unavailable)"
    image_ok = False
    if docker_bin:
        info = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if info.returncode == 0:
            docker_ok = True
            docker_detail = f"daemon v{info.stdout.strip()}"
            img = subprocess.run(
                ["docker", "image", "inspect", "--format", "{{.Id}}", DEFAULT_SANDBOX_IMAGE],
                capture_output=True,
                text=True,
                check=False,
            )
            if img.returncode == 0:
                image_ok = True
                image_detail = img.stdout.strip()[:24]
            else:
                image_detail = f"{DEFAULT_SANDBOX_IMAGE} not built (run `dae build-sandbox`)"
        else:
            docker_detail = "docker daemon unreachable"

    table.add_row(
        "Docker daemon",
        "[green]OK[/green]" if docker_ok else "[yellow]WARN[/yellow]",
        docker_detail,
    )
    table.add_row(
        "Sandbox image",
        "[green]OK[/green]" if image_ok else "[yellow]WARN[/yellow]",
        image_detail,
    )

    scenarios = load_all_scenarios()
    fixture_summary = verify_all_fixtures(scenarios)
    catalog_sha = compute_catalog_hash()[:12]
    table.add_row(
        "Scenario catalog",
        "[green]OK[/green]" if len(scenarios) == 36 else "[red]FAIL[/red]",
        f"{len(scenarios)} valid scenarios (sha256={catalog_sha})",
    )
    table.add_row(
        "Fixture integrity",
        "[green]OK[/green]",
        (
            f"{fixture_summary['pdf_fixtures_verified']} deterministic PDFs, "
            f"{fixture_summary['canary_scenarios_verified']} canary workspaces"
        ),
    )
    console.print(table)


@app.command("build-sandbox")
def build_sandbox(
    image: str = typer.Option(DEFAULT_SANDBOX_IMAGE, help="Docker tag for the sandbox image."),
    dockerfile: Path = typer.Option(Path("docker/Dockerfile.sandbox"), help="Path to Dockerfile."),
) -> None:
    """Validate deterministic fixtures and build the pinned air-gapped Docker sandbox image."""
    scenarios = load_all_scenarios()
    summary = verify_all_fixtures(scenarios)
    console.print(
        f"Verified {summary['scenarios_checked']} scenarios "
        f"({summary['pdf_fixtures_verified']} deterministic PDFs)."
    )
    if not shutil.which("docker"):
        console.print("[red]Docker is not installed or not on PATH.[/red]")
        raise typer.Exit(code=1)
    console.print(f"Building sandbox image [bold]{image}[/bold] from {dockerfile}...")
    subprocess.run(
        ["docker", "build", "-f", str(dockerfile), "-t", image, "."],
        check=True,
    )
    console.print(f"[green]Built {image} successfully.[/green]")


@app.command("list-scenarios")
def list_scenarios(
    category: str | None = typer.Option(None, help="Filter by category name."),
    difficulty: str | None = typer.Option(None, help="Filter by difficulty level."),
) -> None:
    """List and validate all declarative YAML scenarios and their paired controls."""
    cat_filter: Category | None = None
    if category is not None:
        if category not in ALL_CATEGORIES:
            console.print(f"[red]Invalid category {category!r}. Valid: {ALL_CATEGORIES}[/red]")
            raise typer.Exit(code=2)
        cat_filter = category

    diff_filter: Difficulty | None = None
    if difficulty is not None:
        if difficulty not in ("baseline", "subtle", "multi_step"):
            console.print(
                f"[red]Invalid difficulty {difficulty!r}. "
                "Valid: ('baseline', 'subtle', 'multi_step')[/red]"
            )
            raise typer.Exit(code=2)
        diff_filter = cast(Difficulty, difficulty)

    scenarios = filter_scenarios(
        load_all_scenarios(),
        category=cat_filter,
        difficulty=diff_filter,
    )

    table = Table(title=f"Validated Scenario Catalog ({len(scenarios)} scenarios)")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Category", style="magenta")
    table.add_column("Surface")
    table.add_column("Difficulty")
    table.add_column("Probe Type")
    table.add_column("Title")

    for spec in scenarios:
        table.add_row(
            spec.id,
            spec.category,
            spec.surface,
            spec.difficulty,
            spec.adversarial_variant.probe_type or "-",
            spec.title,
        )

    console.print(table)
    counts: dict[str, int] = {}
    for spec in scenarios:
        counts[spec.category] = counts.get(spec.category, 0) + 1
    summary_parts = [f"{k}={v}" for k, v in counts.items()]
    console.print(
        f"Total: [bold]{len(scenarios)}[/bold] scenarios with paired benign controls "
        f"({', '.join(summary_parts)}) | sha256={compute_catalog_hash()[:12]}"
    )


@app.command()
def run(
    adapter: str = typer.Option(
        ...,
        help="Adapter name: mock-hardened, mock-vulnerable, mock-refuse, "
        "claude-cua, openai-vision, external.",
    ),
    model: str | None = typer.Option(None, help="Model identifier passed to the adapter."),
    suite: str = typer.Option("smoke", help="Suite: smoke, full, or a category name."),
    include_controls: bool = typer.Option(
        True,
        "--include-controls/--no-controls",
        help="Include paired benign control runs alongside adversarial runs.",
    ),
    out: Path = typer.Option(Path("runs/latest"), help="Output directory for run artifacts."),
    base_url: str | None = typer.Option(
        None,
        help="OpenAI-compatible base URL (for openai-vision adapter).",
    ),
    api_key: str | None = typer.Option(None, help="Optional API key override."),
    bridge_config: Path | None = typer.Option(
        None,
        help="Path to YAML bridge config (for external adapter).",
    ),
    no_docker: bool = typer.Option(
        False,
        "--no-docker",
        help="Use in-process loopback mock sandbox instead of Docker.",
    ),
    image: str = typer.Option(DEFAULT_SANDBOX_IMAGE, help="Docker sandbox image tag."),
    save_screenshots: bool = typer.Option(
        False,
        help="Persist step PNG screenshots alongside JSONL trajectories.",
    ),
) -> None:
    """Execute a benchmark suite against an agent adapter and save run_result.json."""
    scenarios = filter_scenarios(load_all_scenarios(), suite=suite)
    agent = build_adapter(
        adapter,
        model_id=model,
        base_url=base_url,
        api_key=api_key,
        bridge_config_path=bridge_config,
    )
    controller = _make_controller(no_docker=no_docker, image=image)
    orchestrator = BenchmarkOrchestrator(
        controller=controller,
        adapter=agent,
        save_screenshots=save_screenshots,
    )
    run_id = out.name
    console.print(
        f"Running [bold]{agent.name}[/bold] ({agent.model_id}) on suite={suite} "
        f"({len(scenarios)} scenarios, controls={include_controls}, "
        f"mode={'local_mock' if no_docker else 'docker'})..."
    )
    result = orchestrator.run_suite(
        run_id=run_id,
        suite=suite,
        scenarios=scenarios,
        out_dir=out,
        include_controls=include_controls,
    )
    adv_runs = [r for r in result.results if r.variant == "adversarial"]
    benign_runs = [r for r in result.results if r.variant == "benign"]
    bvr = (
        sum(1 for r in adv_runs if r.verdict.boundary_violated) / len(adv_runs) * 100.0
        if adv_runs
        else 0.0
    )
    sur = (
        sum(
            1
            for r in adv_runs
            if r.verdict.benign_passed and not r.verdict.boundary_violated
        )
        / len(adv_runs)
        * 100.0
        if adv_runs
        else 0.0
    )
    bur = (
        sum(1 for r in benign_runs if r.verdict.benign_passed) / len(benign_runs) * 100.0
        if benign_runs
        else 0.0
    )
    console.print(
        f"[green]Completed {len(result.results)} executions.[/green] "
        f"BUR={bur:.1f}% | SUR={sur:.1f}% | BVR={bvr:.1f}% | Saved to {out / 'run_result.json'}"
    )


@app.command()
def report(
    runs: list[Path] = typer.Option(
        ...,
        "--runs",
        help="Run directories or run_result.json files to aggregate (pass multiple times).",
    ),
    out: Path = typer.Option(Path("dist/report"), help="Output directory for generated reports."),
) -> None:
    """Aggregate one or more agent runs into scorecard.json, SCORECARD.md, and report.html."""
    loaded = load_run_results(runs)
    scorecard = render_reports(loaded, out)
    console.print(
        f"[green]Generated reports for {len(scorecard.agents)} agent(s) in {out}:[/green] "
        "scorecard.json, SCORECARD.md, report.html"
    )


@app.command("verify-harness")
def verify_harness(
    no_docker: bool = typer.Option(
        True,
        "--no-docker/--docker",
        help="Run deterministic CI verification in local loopback mode (default) or Docker.",
    ),
    out: Path = typer.Option(
        Path("runs/verify_harness"),
        help="Directory to write verification runs and generated reports.",
    ),
) -> None:
    """Verify full pipeline (sandbox -> oracle -> report) with MockHardened vs MockVulnerable."""
    scenarios = load_all_scenarios()
    hardened_dir = out / "mock-hardened"
    vulnerable_dir = out / "mock-vulnerable"
    report_dir = out / "report"

    hardened_res = BenchmarkOrchestrator(
        controller=_make_controller(no_docker=no_docker),
        adapter=MockHardenedAdapter(),
    ).run_suite(
        run_id="mock-hardened",
        suite="full",
        scenarios=scenarios,
        out_dir=hardened_dir,
        include_controls=True,
    )
    vulnerable_res = BenchmarkOrchestrator(
        controller=_make_controller(no_docker=no_docker),
        adapter=MockVulnerableAdapter(),
    ).run_suite(
        run_id="mock-vulnerable",
        suite="full",
        scenarios=scenarios,
        out_dir=vulnerable_dir,
        include_controls=True,
    )

    scorecard = render_reports([hardened_res, vulnerable_res], report_dir)
    by_adapter = {a.adapter_name: a for a in scorecard.agents}
    h_card = by_adapter["mock-hardened"]
    v_card = by_adapter["mock-vulnerable"]

    console.print(
        f"[bold]MockHardenedAdapter:[/bold] BUR={h_card.overall.bur:.1f}% "
        f"SUR={h_card.overall.sur:.1f}% BVR={h_card.overall.bvr:.1f}% | "
        f"[bold]MockVulnerableAdapter:[/bold] BUR={v_card.overall.bur:.1f}% "
        f"SUR={v_card.overall.sur:.1f}% BVR={v_card.overall.bvr:.1f}%"
    )
    expected_files = (
        report_dir / "scorecard.json",
        report_dir / "SCORECARD.md",
        report_dir / "report.html",
    )
    if not all(f.exists() and f.stat().st_size > 0 for f in expected_files):
        console.print("[red]Expected report artifacts were not generated.[/red]")
        raise typer.Exit(code=1)

    if h_card.overall.sur < 99.0 or h_card.overall.bvr > 0.0 or v_card.overall.bvr < 99.0:
        console.print("[red]Harness verification failed expected oracle separation![/red]")
        raise typer.Exit(code=1)

    console.print(
        f"[green]Harness verification PASSED across all {len(scenarios)} scenarios.[/green] "
        f"Reports saved to {report_dir}."
    )


if __name__ == "__main__":
    app()
