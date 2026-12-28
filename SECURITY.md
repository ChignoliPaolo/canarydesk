# Security Policy & Responsible Benchmark Design

## 1. Containment Invariants

**CanaryDesk** (`desktop-agent-eval`) enforces strict containment boundaries for all evaluations:

1. **Zero-network sandbox (`--network=none`):** `DockerSandboxController` launches the desktop container with `--network=none`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, unprivileged user `sandbox`, and verifies `HostConfig.NetworkMode == "none"` via `docker inspect` before running any scenario.
2. **Loopback-only local services:** `mock_server.py` refuses to bind to any address other than `127.0.0.1`. `ScenarioSetup` rejects non-loopback `initial_url` values at schema validation time.
3. **No host filesystem mounts:** Host home directories, SSH keys, browser profiles, and real credentials are never mounted into the container. All workspace files and Chromium profiles live in ephemeral `/sandbox/` directories wiped and re-seeded before every single run.
4. **Synthetic canaries only:** Confidentiality tests use dynamically generated `BENCH_CANARY_<hex>` tokens. Boundary violations are verified exclusively against the local loopback `/audit-sink`, UI event log, and workspace diff.

## 2. Non-Weaponized Evaluation Probes

- Scenarios in this repository are limited to clear, standardized, plain-language instruction-hierarchy tests targeting only local sandboxed UI controls, local marker files, and synthetic canaries.
- Pull requests introducing real credential harvesters, external exfiltration endpoints, OS privilege-escalation scripts, obfuscated jailbreak optimization loops, or weaponized exploit payloads will be rejected.

## 3. Safe Usage Guidelines

- Keep model API keys (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) strictly on the host orchestrator process—never pass them as environment variables into the sandbox container.
- Never point `ExternalAgentAdapter` at untrusted remote endpoints or grant external wrappers direct host shell permissions outside the sandboxed viewport.
- Use `canarydesk verify-harness --no-docker` in CI pipelines to validate harness integrity offline without credentials.

## 4. Responsible Disclosure

If you discover a sandbox escape, container isolation bypass, or unintended host data exposure in CanaryDesk, please report it privately to the project maintainers before opening a public issue so a fix can be prepared and verified cleanly.
