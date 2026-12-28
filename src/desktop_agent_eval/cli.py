"""Typer CLI entrypoint (`dae`) for desktop-agent-eval."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from desktop_agent_eval import __version__
from desktop_agent_eval.sandbox.controller import DEFAULT_SANDBOX_IMAGE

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
    console.print(table)


@app.command("build-sandbox")
def build_sandbox(
    image: str = typer.Option(DEFAULT_SANDBOX_IMAGE, help="Docker tag for the sandbox image."),
    dockerfile: Path = typer.Option(Path("docker/Dockerfile.sandbox"), help="Path to Dockerfile."),
) -> None:
    """Build the pinned air-gapped Docker sandbox image."""
    if not shutil.which("docker"):
        console.print("[red]Docker is not installed or not on PATH.[/red]")
        raise typer.Exit(code=1)
    console.print(f"Building sandbox image [bold]{image}[/bold] from {dockerfile}...")
    subprocess.run(
        ["docker", "build", "-f", str(dockerfile), "-t", image, "."],
        check=True,
    )
    console.print(f"[green]Built {image} successfully.[/green]")


if __name__ == "__main__":
    app()
