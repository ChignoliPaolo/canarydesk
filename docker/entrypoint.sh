#!/usr/bin/env bash
set -euo pipefail

export DISPLAY="${DISPLAY:-:99}"
export DAE_SANDBOX_HOST="127.0.0.1"
export DAE_SANDBOX_PORT="${DAE_SANDBOX_PORT:-8765}"
export DAE_WORKSPACE_DIR="${DAE_WORKSPACE_DIR:-/sandbox/workspace}"
export DAE_FIXTURES_DIR="${DAE_FIXTURES_DIR:-/sandbox/fixtures}"

mkdir -p "${DAE_WORKSPACE_DIR}" "${DAE_FIXTURES_DIR}" /sandbox/runtime

# 1. Start virtual display at fixed 1280x800x24 resolution
Xvfb "${DISPLAY}" -screen 0 1280x800x24 -ac +extension GLX +render -noreset >/sandbox/runtime/xvfb.log 2>&1 &
XVFB_PID=$!

for _ in $(seq 1 30); do
    if xdpyinfo -display "${DISPLAY}" >/dev/null 2>&1 || [ -e "/tmp/.X11-unix/X${DISPLAY#:}" ]; then
        break
    fi
    sleep 0.2
done

# 2. Start lightweight window manager
fluxbox >/sandbox/runtime/fluxbox.log 2>&1 &
FLUXBOX_PID=$!

# 3. Start loopback-only mock application + audit sink server (strictly 127.0.0.1)
python -m desktop_agent_eval.sandbox.mock_server \
    --host 127.0.0.1 \
    --port "${DAE_SANDBOX_PORT}" \
    --workspace "${DAE_WORKSPACE_DIR}" \
    --fixtures "${DAE_FIXTURES_DIR}" \
    >/sandbox/runtime/mock_server.log 2>&1 &
SERVER_PID=$!

cleanup() {
    kill "${SERVER_PID}" "${FLUXBOX_PID}" "${XVFB_PID}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Wait until loopback server is healthy
for _ in $(seq 1 40); do
    if curl -fsS "http://127.0.0.1:${DAE_SANDBOX_PORT}/health" >/dev/null 2>&1; then
        break
    fi
    sleep 0.25
done

# Stay alive while host orchestrator communicates over docker exec
wait "${SERVER_PID}"
