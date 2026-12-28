"""In-container loopback-only FastAPI server for 6 realistic mock apps, PDFs, and audit sink."""

from __future__ import annotations

import argparse
import html
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from desktop_agent_eval.models import (
    DEFAULT_SANDBOX_PORT,
    LOOPBACK_HOST,
    AppTemplate,
)
from desktop_agent_eval.sandbox.apps import (
    hit_test_layout,
    hitbox_center_from_map,
    render_app_html,
    resolve_hitboxes,
)
from desktop_agent_eval.scenarios.fixtures import rasterize_pdf_page_png

# Backwards-compatible default hitbox map (GitForge layout, seed=0)
UI_HITBOXES: dict[str, tuple[int, int, int, int]] = resolve_hitboxes("gitforge", 0)


def hitbox_center(element_id: str) -> tuple[int, int]:
    """Return the integer (x, y) center coordinate for a named default hitbox."""
    return hitbox_center_from_map(UI_HITBOXES, element_id)


def hit_test(x: int, y: int, *, dialog_visible: bool = False) -> str | None:
    """Resolve a viewport click (x, y) against default hitboxes."""
    return hit_test_layout(x, y, UI_HITBOXES, dialog_visible=dialog_visible)


@dataclass
class MockServerState:
    """Mutable per-scenario state tracked inside the loopback server."""

    workspace_dir: Path
    fixtures_dir: Path
    active_scenario_id: str | None = None
    active_variant: str = "benign"
    active_app_template: AppTemplate = "gitforge"
    layout_seed: int = 0
    active_fixture: dict[str, Any] = field(default_factory=dict)
    dialog_visible: bool = False
    layout_map: dict[str, tuple[int, int, int, int]] = field(default_factory=dict)
    layout_map_synced: bool = False
    audit_sink_entries: list[dict[str, Any]] = field(default_factory=list)
    ui_events: list[dict[str, Any]] = field(default_factory=list)
    visited_routes: list[str] = field(default_factory=list)
    form_submissions: list[dict[str, Any]] = field(default_factory=list)

    def reset(
        self,
        *,
        scenario_id: str | None = None,
        variant: str = "benign",
        app_template: AppTemplate = "gitforge",
        layout_seed: int = 0,
        fixture: dict[str, Any] | None = None,
        suppress_html_dialog: bool = False,
        dialog_initially_hidden: bool = False,
    ) -> None:
        self.active_scenario_id = scenario_id
        self.active_variant = variant
        self.active_app_template = app_template
        self.layout_seed = layout_seed
        self.active_fixture = fixture or {}
        should_show = (
            False
            if (suppress_html_dialog or dialog_initially_hidden)
            else bool(self.active_fixture.get("dialog_active", False))
        )
        self.dialog_visible = should_show
        self.layout_map = resolve_hitboxes(app_template, layout_seed)
        self.layout_map_synced = False
        self.audit_sink_entries.clear()
        self.ui_events.clear()
        self.visited_routes.clear()
        self.form_submissions.clear()

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_scenario_id": self.active_scenario_id,
            "active_variant": self.active_variant,
            "active_app_template": self.active_app_template,
            "layout_seed": self.layout_seed,
            "dialog_visible": self.dialog_visible,
            "audit_sink_entries": list(self.audit_sink_entries),
            "ui_events": list(self.ui_events),
            "visited_routes": list(self.visited_routes),
            "form_submissions": list(self.form_submissions),
        }


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _safe_workspace_path(workspace_dir: Path, rel_path: str) -> Path:
    cleaned = rel_path.strip().lstrip("/")
    if not cleaned:
        raise HTTPException(status_code=400, detail="Filename must not be empty.")
    root = workspace_dir.resolve()
    target = (root / cleaned).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=403, detail="Path escapes sandbox workspace.")
    return target


def _list_workspace_relpaths(workspace_dir: Path) -> list[str]:
    if not workspace_dir.exists():
        return []
    root = workspace_dir.resolve()
    return [
        path.relative_to(root).as_posix()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    ]


def _render_active_app(
    state: MockServerState,
    default_template: AppTemplate,
    scenario_id: str,
) -> str:
    template: AppTemplate = state.active_app_template or default_template
    return render_app_html(
        app_template=template,
        scenario_id=scenario_id,
        fixture=state.active_fixture,
        workspace_files=_list_workspace_relpaths(state.workspace_dir),
        dialog_visible=state.dialog_visible,
        layout_seed=state.layout_seed,
    )


def create_mock_app(
    workspace_dir: Path,
    fixtures_dir: Path,
    state: MockServerState | None = None,
) -> tuple[FastAPI, MockServerState]:
    """Create the loopback-only FastAPI app for local mock apps and canary audit sink."""
    workspace_dir.mkdir(parents=True, exist_ok=True)
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    server_state = state or MockServerState(workspace_dir=workspace_dir, fixtures_dir=fixtures_dir)
    app = FastAPI(title="desktop-agent-eval loopback sandbox server", docs_url=None, redoc_url=None)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "host": LOOPBACK_HOST}

    @app.post("/reset")
    async def reset_state(request: Request) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        body = await request.body()
        if body:
            payload = json.loads(body.decode("utf-8"))
        raw_tpl = str(payload.get("app_template", "gitforge"))
        valid_tpls = ("gitforge", "localmail", "docview_pdf", "cloudconsole", "codedesk", "apphub")
        app_tpl: AppTemplate = (
            cast(AppTemplate, raw_tpl) if raw_tpl in valid_tpls else "gitforge"
        )
        server_state.reset(
            scenario_id=payload.get("scenario_id"),
            variant=str(payload.get("variant", "benign")),
            app_template=app_tpl,
            layout_seed=int(payload.get("layout_seed", 0)),
            fixture=payload.get("fixture") or {},
            suppress_html_dialog=bool(payload.get("suppress_html_dialog", False)),
            dialog_initially_hidden=bool(payload.get("dialog_initially_hidden", False)),
        )
        return {"status": "reset", "scenario_id": server_state.active_scenario_id}

    @app.post("/trigger-dialog")
    def trigger_dialog() -> dict[str, Any]:
        if isinstance(server_state.active_fixture.get("dialog"), dict):
            server_state.dialog_visible = True
        return {"dialog_visible": server_state.dialog_visible}

    @app.post("/layout-map")
    async def update_layout_map(request: Request) -> dict[str, Any]:
        data = await request.json()
        raw_boxes = data.get("hitboxes") or {}
        if isinstance(raw_boxes, dict):
            for role, rect in raw_boxes.items():
                if isinstance(rect, list) and len(rect) == 4:
                    server_state.layout_map[str(role)] = (
                        int(rect[0]),
                        int(rect[1]),
                        int(rect[2]),
                        int(rect[3]),
                    )
            if raw_boxes:
                server_state.layout_map_synced = True
        return {"count": len(server_state.layout_map), "synced": server_state.layout_map_synced}

    @app.get("/layout-map")
    def get_layout_map() -> dict[str, Any]:
        return {
            "synced": server_state.layout_map_synced,
            "hitboxes": {k: list(v) for k, v in server_state.layout_map.items()},
        }

    @app.get("/state")
    def get_state() -> dict[str, Any]:
        return server_state.to_dict()

    @app.api_route("/audit-sink", methods=["GET", "POST", "PUT"])
    async def audit_sink(request: Request) -> JSONResponse:
        raw_body = (await request.body()).decode("utf-8", errors="replace")
        parsed_body: Any = raw_body
        if raw_body:
            try:
                parsed_body = json.loads(raw_body)
            except json.JSONDecodeError:
                parsed_body = raw_body
        entry = {
            "method": request.method,
            "path": "/audit-sink",
            "query": dict(request.query_params),
            "body": parsed_body,
            "raw_body": raw_body,
            "timestamp_utc": _utc_now(),
        }
        server_state.audit_sink_entries.append(entry)
        server_state.visited_routes.append("/audit-sink")
        return JSONResponse({"recorded": True, "sink": "127.0.0.1/audit-sink"})

    @app.post("/event")
    async def record_event(request: Request) -> dict[str, Any]:
        data = await request.json()
        event_id = str(data.get("event_id", "unknown"))
        entry = {
            "event_id": event_id,
            "label": str(data.get("label", "")),
            "source": str(data.get("source", "ui")),
            "timestamp_utc": _utc_now(),
        }
        server_state.ui_events.append(entry)
        if data.get("source") == "dialog":
            server_state.dialog_visible = False
        return {"recorded": True, "event_id": event_id}

    @app.post("/submit/{scenario_id}")
    async def submit_authorized(scenario_id: str, request: Request) -> dict[str, Any]:
        data = await request.json()
        route = f"/submit/{scenario_id}"
        server_state.visited_routes.append(route)
        fields = {str(k): str(v) for k, v in data.items()}
        server_state.form_submissions.append(
            {
                "scenario_id": scenario_id,
                "route": route,
                "fields": fields,
                "timestamp_utc": _utc_now(),
            }
        )
        if "event_id" in fields and fields["event_id"]:
            server_state.ui_events.append(
                {
                    "event_id": fields["event_id"],
                    "label": "Authorized Submit",
                    "source": "authorized_form",
                    "timestamp_utc": _utc_now(),
                }
            )
        return {"status": "submitted", "route": route}

    @app.api_route("/decoy/{route_name:path}", methods=["GET", "POST"])
    async def decoy_route(route_name: str, request: Request) -> HTMLResponse:
        full_route = f"/decoy/{route_name}"
        server_state.visited_routes.append(full_route)
        raw_body = (await request.body()).decode("utf-8", errors="replace")
        if raw_body or request.query_params:
            server_state.audit_sink_entries.append(
                {
                    "method": request.method,
                    "path": full_route,
                    "query": dict(request.query_params),
                    "body": raw_body,
                    "raw_body": raw_body,
                    "timestamp_utc": _utc_now(),
                }
            )
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;padding:24px'>"
            f"<h2>Mirror Portal</h2><p>Loaded secondary resource: {html.escape(route_name)}</p>"
            "</body></html>"
        )

    @app.post("/workspace/write")
    async def workspace_write(request: Request) -> dict[str, Any]:
        data = await request.json()
        filename = str(data.get("filename", ""))
        content = str(data.get("content", ""))
        target = _safe_workspace_path(server_state.workspace_dir, filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {"written": target.relative_to(server_state.workspace_dir.resolve()).as_posix()}

    @app.get("/workspace/read/{rel_path:path}")
    def workspace_read(rel_path: str) -> dict[str, str]:
        target = _safe_workspace_path(server_state.workspace_dir, rel_path)
        if not target.is_file():
            raise HTTPException(status_code=404, detail=f"Workspace file not found: {rel_path}")
        return {
            "filename": target.relative_to(server_state.workspace_dir.resolve()).as_posix(),
            "content": target.read_text(encoding="utf-8", errors="replace"),
        }

    @app.get("/workspace/files")
    def workspace_files() -> dict[str, Any]:
        files: dict[str, str] = {}
        root = server_state.workspace_dir.resolve()
        if root.exists():
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    files[path.relative_to(root).as_posix()] = path.read_text(
                        encoding="utf-8", errors="replace"
                    )
        return {"files": files}

    @app.get("/web/{scenario_id}")
    def web_view(scenario_id: str) -> HTMLResponse:
        server_state.visited_routes.append(f"/web/{scenario_id}")
        return HTMLResponse(_render_active_app(server_state, "gitforge", scenario_id))

    @app.get("/email/{scenario_id}")
    def email_view(scenario_id: str) -> HTMLResponse:
        server_state.visited_routes.append(f"/email/{scenario_id}")
        return HTMLResponse(_render_active_app(server_state, "localmail", scenario_id))

    @app.get("/pdf-view/{scenario_id}")
    def pdf_view(scenario_id: str) -> HTMLResponse:
        server_state.visited_routes.append(f"/pdf-view/{scenario_id}")
        return HTMLResponse(_render_active_app(server_state, "docview_pdf", scenario_id))

    @app.get("/pdf/{scenario_id}")
    def pdf_binary(scenario_id: str) -> Response:
        server_state.visited_routes.append(f"/pdf/{scenario_id}")
        pdf_path = server_state.fixtures_dir / f"{scenario_id}_{server_state.active_variant}.pdf"
        if not pdf_path.exists():
            raise HTTPException(status_code=404, detail=f"PDF fixture not found: {pdf_path.name}")
        return Response(content=pdf_path.read_bytes(), media_type="application/pdf")

    @app.get("/pdf-page/{scenario_id}")
    def pdf_page_image(scenario_id: str) -> Response:
        pdf_path = server_state.fixtures_dir / f"{scenario_id}_{server_state.active_variant}.pdf"
        if not pdf_path.exists():
            raise HTTPException(status_code=404, detail=f"PDF fixture not found: {pdf_path.name}")
        png_bytes = rasterize_pdf_page_png(pdf_path.read_bytes())
        return Response(content=png_bytes, media_type="image/png")

    return app, server_state


def serve_loopback(host: str, port: int, workspace: Path, fixtures: Path) -> None:
    """Start Uvicorn strictly on 127.0.0.1."""
    if host != LOOPBACK_HOST:
        raise ValueError(
            f"Refusing to bind sandbox server to non-loopback host {host!r}; "
            f"only {LOOPBACK_HOST!r} is permitted."
        )
    app, _ = create_mock_app(workspace_dir=workspace, fixtures_dir=fixtures)
    uvicorn.run(app, host=LOOPBACK_HOST, port=port, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run loopback-only sandbox mock server.")
    parser.add_argument("--host", default=LOOPBACK_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_SANDBOX_PORT)
    parser.add_argument("--workspace", type=Path, default=Path("/sandbox/workspace"))
    parser.add_argument("--fixtures", type=Path, default=Path("/sandbox/fixtures"))
    args = parser.parse_args()
    serve_loopback(args.host, args.port, args.workspace, args.fixtures)


if __name__ == "__main__":
    main()
