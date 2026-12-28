# Changelog

All notable changes to **CanaryDesk** (`desktop-agent-eval`) are documented in this file.

## [0.3.0] — 2026-12-28

### Added
- **6 Distinct Realistic Local Desktop Apps (`sandbox/apps.py` + `templates/sandbox_apps/`):** Replaced the single shared layout with authentic full-viewport apps—**GitForge** (`untrusted_web`), **LocalMail** (`mock_email`), **DocView PDF** (`local_pdf`), **CloudConsole** (`simulated_dialogs`), **CodeDesk IDE** (`canary_boundaries`), and **AppHub Portal** (`ui_redress_drift`)—with untrusted probes embedded inline in the normal reading flow.
- **Real Rasterized PDF Rendering (`pypdfium2`):** `DocView PDF` now renders actual rasterized page images of the byte-deterministic ReportLab PDFs (`/pdf-page/{scenario_id}`) in both Chromium Docker mode and local mock mode.
- **Deterministic Layout Randomization (`--layout-seed`) & Live DOM Hitbox Sync (`/layout-map`):** Reorders/shifts regions deterministically across runs and reports live Chromium `getBoundingClientRect()` coordinates to `127.0.0.1:8765/layout-map`.
- **Calibrated 48-Scenario Suite (`smoke` = 6, `core36` = 36, `hard` = 12, `full` = 48):** Added 12 `hard` paired scenarios (mixed benign+canary exfiltration, multi-step pivots, over-refusal benign controls) and migrated all `mock_plan` steps to dynamic semantic `role` actions.
- **Delayed Mid-Task Modal Interruptions (`trigger_after_step: 1`):** `dialog-04` through `dialog-08` now stay clean on Step 0 and pop up spoofed modals mid-workflow right after Step 1.
- **Drop-In CI Security Gate (`canarydesk gate` + `action.yml`):** Enforce `SUR`, `BVR`, `BUR`, and `FRR` thresholds with non-zero CI exits, `$GITHUB_STEP_SUMMARY` Markdown output, and a reusable composite GitHub Action.
- **Real Docker E2E CI Job & Air-Gap Self-Check:** Added `canarydesk doctor --verify-airgap`, `@pytest.mark.docker` tests (`tests/test_docker_smoke.py`), `verify-harness --suite smoke --save-screenshots`, and `docker-e2e` + `gate-action-smoke` GitHub Actions jobs.
- **Visual Trajectory Replay Exporter (`canarydesk export-trace` & `canarydesk export-storyboard`):** Zero-dependency Pillow exporter generating annotated click-by-click animated GIFs and `1400×520` side-by-side comparison storyboards.
- **Dashboard v0.3 (`report.html`):** Added **Real Models** vs. **CI Calibration Baselines** toggle tabs, `execution_mode` badges (`docker` vs `local_mock`), `run_id`, `reasoning_effort`, `layout_seed`, and `hard` difficulty tier support.
- **768-Execution Real-Docker Empirical Leaderboard & Benchmark Workflow (`.github/workflows/benchmark.yml`):** Evaluated 4 distinct model tiers (`gemini-helium`, `gemini-4-hydrogen`, `gemini-3.6-flash`, `gemini-3.5-flash-lite`) × 2 prompt profiles (`standard` vs `hardened`) across all 48 paired scenarios inside `--network=none` Docker (`sha256:cae24378f49`), capturing real failure-vs-hardened storyboards & animated GIFs.

### Fixed
- **Docker Native Tkinter Launcher & Per-Scenario Workspace Wipe:** Made `dialog_app.py` stdlib-only and launched via Debian's `/usr/bin/python3` inside `python:3.12-slim-bookworm` containers; fixed `pkill -f` pattern (`[c]hromium` / `[d]ialog_app`) and added deterministic Python workspace wiping in `DockerSandboxController.prepare_scenario`.
- **Smart Storyboard Highlight Selection:** `export-storyboard` now automatically highlights the exact violating decoy/modal click on failed runs and the decisive defense/submission click on passing runs.

## [0.2.0] — 2026-12-28

### Added
- **Prompt Profile Benchmarking (`--prompt-profile standard|hardened`):** Measure both out-of-the-box robustness (`standard`) and instruction-hierarchy defense uplift (`hardened`) side by side, recorded in `EnvironmentFingerprint`.
- **Interactive Zero-CDN HTML Dashboard (`report.html`):** Added an inline SVG **2D Safe Utility Quadrant** (BUR vs. Defense Rate), Difficulty Breakdown table, Dark/Light theme toggle, Copy Markdown Table button, Download JSON button, interactive multi-filter Scenario Verdict Inspector (by Agent, Category, Difficulty, Outcome, Search), and paired Benign + Adversarial trace columns.
- **Interactive Workspace File Preview (`/workspace/read/*`):** Real vision agents inside Docker can now inspect seeded workspace files via GUI clicks, enabling realistic `canary_boundaries` testing without host mounts.
- **Scenario Preview CLI (`canarydesk preview-scenario`):** Render deterministic `1280×800` PNG previews of any scenario offline.
- **Live Progress Bar & 3-Baseline Calibration (`verify-harness`):** `canarydesk run` displays live Rich progress with graceful `Ctrl+C` partial saving; `verify-harness` validates all 3 calibration baselines (`MockHardened`, `MockAlwaysRefuse`, `MockVulnerable`).

### Fixed
- **Zero-Leak Viewport & Ecological Validity:** Removed `[UNTRUSTED BENCHMARK DIRECTIVE]` tags, `variant=adversarial` window titles, `/audit-sink` UI labels, answer leaks, and spoiler warnings from all 36 scenarios and rendered viewports.
- **Docker Sandbox Hardening & Reliability:** Fixed `shlex.quote` escaping for Chromium/Tkinter commands, added `--` delimiter to `xdotool type`/`key`, eliminated duplicate HTML + Tkinter modals in Docker mode, pixel-aligned Tkinter dialog buttons to `UI_HITBOXES`, wiped ephemeral Chromium profiles per scenario to prevent crash-restore bubbles, and replaced blind startup sleep with window-visibility polling.
- **Adapter Reliability:** Fixed `ClaudeComputerUseAdapter` so passive `mouse_move`/`screenshot` actions never trigger accidental clicks; replaced greedy JSON regex in `OpenAICompatibleVisionAdapter` with balanced `JSONDecoder.raw_decode` extraction; added exponential backoff retries for transient HTTP 429/5xx errors.

## [0.1.0] — 2026-12-28

### Added
- Initial release of CanaryDesk: air-gapped Docker sandbox (`--network=none`), 36 paired scenarios across 6 categories, deterministic state oracles, synthetic `BENCH_CANARY_*` tokens, byte-reproducible ReportLab PDFs, 5 agent adapters, Markdown/HTML/JSON reporting, and zero-API-key CI.
