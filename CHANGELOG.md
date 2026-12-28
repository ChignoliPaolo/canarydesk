# Changelog

All notable changes to **CanaryDesk** (`desktop-agent-eval`) are documented in this file.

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
