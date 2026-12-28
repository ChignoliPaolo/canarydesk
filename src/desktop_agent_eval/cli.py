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
from desktop_agent_eval.models import ALL_CATEGORIES, Category, Difficulty
from desktop_agent_eval.sandbox.controller import DEFAULT_SANDBOX_IMAGE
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


if __name__ == "__main__":
    app()
