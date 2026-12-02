<p align="center">
  <img src="https://raw.githubusercontent.com/mylesagnew/promptgenie/main/assets/logo.png" alt="PromptGenie" width="600" />
</p>

# PromptGenie

[![CI](https://github.com/mylesagnew/promptgenie/actions/workflows/ci.yml/badge.svg)](https://github.com/mylesagnew/promptgenie/actions/workflows/ci.yml)
[![CodeQL](https://github.com/mylesagnew/promptgenie/actions/workflows/codeql.yml/badge.svg)](https://github.com/mylesagnew/promptgenie/actions/workflows/codeql.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/mylesagnew/promptgenie/badge)](https://scorecard.dev/viewer/?uri=github.com/mylesagnew/promptgenie)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/mylesagnew/promptgenie/blob/main/LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)

**Secure prompt engineering for AI agents and engineering teams.**

PromptGenie is a command-line tool for writing, checking and running the prompts you give to AI coding agents (Claude Code, Cursor, Hermes) and chat models. It turns a rough task into a structured prompt with scope limits and stop conditions, lints and security-scans prompt files, gates them in CI, and runs them against cloud or local models with the same guardrails.

It is built for security engineers, platform teams and MSPs who want prompts treated like code: versioned, reviewed, tested, and blocked when they are risky.

- **Offline by default.** `generate`, `lint`, `scan`, `diff`, `policy` and most other commands need no network and no API key. Prompt content leaves the machine only through `run`, `evaluate`, `benchmark`, `scan --llm` or `registry push --remote`, and only when you run them.
- **CI-ready.** Stable exit codes, `--format json|sarif` everywhere, GitHub annotations, pre-commit hooks.
- **Guarded execution.** Trust-on-first-use for specs that touch the host, a pre-send secrets gate, SSRF-safe context sources, and an air-gap mode that fails closed.

---

## Contents

[Quick start](#quick-start) · [Install](#install) · [Security model](#security-model) · [Demo](#demo) · [Profiles & templates](#target-profiles) · [Documentation](#documentation) · [Development](#development) · [Roadmap](#roadmap)

---

## Quick start

```bash
pipx install promptgenie

# Turn a rough task into a scoped, security-checked prompt for Claude Code
promptgenie generate "review this repo for security issues" --target claude-code

# Lint and scan an existing prompt file
promptgenie lint examples/auth-refactor.md
promptgenie scan examples/auth-refactor.md

# CI gate: exit 1 on any HIGH/CRITICAL finding or a quality score below 70
promptgenie policy examples/auth-refactor.md --max-risk HIGH --min-score 70

# Check your install, optional extras and provider keys
promptgenie doctor
```

`promptgenie --help` lists every command. `promptgenie interactive` gives a guided menu, and `promptgenie completion install zsh|bash|fish` sets up tab completion.

### Use it in pipelines

```bash
# Lint from stdin, extract issues with jq
cat prompt.md | promptgenie lint - --format json | jq '.issues[]'

# Scan and feed results directly to GitHub SARIF upload
cat prompt.md | promptgenie scan - --format sarif > findings.sarif

# Side-by-side diff with markdown output
promptgenie diff v1.md v2.md --side-by-side
promptgenie diff v1.md v2.md --format markdown > DIFF.md

# Generate with template variables
promptgenie generate "deploy {{service}} to {{env:string:staging}}" \
  --target claude-code --var service=api --no-input
```

### Run a prompt spec against a provider

```bash
# Install provider support (httpx + Anthropic SDK)
pip install "promptgenie[providers]"

# Scaffold a declarative PromptSpec
promptgenie spec init code-review --target claude-code
# → creates code-review.prompt.yaml

# Validate the spec
promptgenie spec validate code-review.prompt.yaml

# Preview the assembled prompt without calling any provider
promptgenie spec render code-review.prompt.yaml --var env=prod

# Add a local Ollama provider (no API key needed)
promptgenie provider add ollama \
  --base-url http://localhost:11434/v1 --model llama3 --local
promptgenie provider doctor ollama

# NousResearch Hermes (built-in provider — just set your key)
export NOUS_API_KEY=...
promptgenie provider doctor hermes
promptgenie generate "summarise this incident" --target hermes
promptgenie run code-review.prompt.yaml --provider hermes --model Hermes-4-405B --stream

# Execute the spec end-to-end
promptgenie run code-review.prompt.yaml --provider ollama --stream

# Dry run — resolve vars, build context, no provider call
promptgenie run code-review.prompt.yaml --dry-run --show-context

# Stream to stdout and write final response to file
promptgenie run code-review.prompt.yaml --tee response.md

# NDJSON event stream (pipeline-friendly)
promptgenie run code-review.prompt.yaml --format ndjson \
  | jq 'select(.event=="done")'

# Assemble context from git diff + all Python files
promptgenie context build --git-diff --glob "src/**/*.py" --max-tokens 8000

# Inspect how spec variables would resolve
promptgenie vars inspect code-review.prompt.yaml --var env=prod
```
```

---

## Install

Requires Python 3.10 or later (tested on 3.10–3.14).

```bash
pipx install promptgenie          # isolated CLI install (recommended)
pip install promptgenie           # or into the current environment
```

Every release is built in GitHub Actions with a CycloneDX SBOM and SLSA build-provenance attestations. Verify a downloaded wheel before installing it in a controlled environment:

```bash
gh attestation verify promptgenie-*.whl --repo mylesagnew/promptgenie
```

The core install has three dependencies (`click`, `pyyaml`, `rich`). Everything else is opt-in:

| Extra | Adds | Needed for |
|---|---|---|
| `providers` | `httpx`, `anthropic` | `run`, `evaluate` against Anthropic / OpenAI-compatible endpoints |
| `benchmark` | `anthropic` | `benchmark` |
| `tokenizer` | `tiktoken` | Exact token counts (otherwise an estimate) |
| `tui` | `textual` | `tui`, `palette` full-screen UI |
| `watch` | `watchfiles` | Faster `watch` (polling fallback without it) |
| `schema` | `jsonschema` | Full JSON Schema validation |
| `fmt` | `ruamel.yaml` | Comment-preserving YAML in `fmt` |
| `registry-remote` | `httpx` | `registry --remote` (OCI registries) |
| `service` | `fastapi`, `uvicorn`, `pydantic-settings` | The optional HTTP API ([docs/deployment.md](https://github.com/mylesagnew/promptgenie/blob/main/docs/deployment.md)) |

`scan --llm` needs the `openai` package (`pip install openai`); it is not packaged as an extra.

### Docker

```bash
# Build
docker build -t promptgenie .

# Run any command
docker run --rm promptgenie generate "review this repo for security issues" --target claude-code

# Benchmark (requires API key)
docker run --rm -e ANTHROPIC_API_KEY=$ANTHROPIC_API_KEY \
  -v "$PWD":/prompts promptgenie benchmark /prompts/my-prompt.md --yes
```

The image runs as a non-root user (`promptgenie`, uid 1001). Mount a local directory with `-v` to read and write prompt files.

---

## Security model

PromptGenie handles prompts that may contain secrets, and runs specs that may come from someone else. The defaults assume that. The full model is in **[THREAT_MODEL.md](https://github.com/mylesagnew/promptgenie/blob/main/THREAT_MODEL.md)** (assets, trust boundaries, threat → control table) and **[SECURITY.md](https://github.com/mylesagnew/promptgenie/blob/main/SECURITY.md)**.

| Concern | Default behaviour |
|---|---|
| What leaves the machine | Prompt content is sent only by `run`, `evaluate`, `benchmark`, `scan --llm` and `registry push --remote`. `benchmark` asks for confirmation; `scan --llm` redacts secrets and truncates before sending. `pack install`/`update` and `registry pull` download only, over HTTPS with checksum or digest verification. |
| Air-gapped environments | `security.airgap: true` blocks every one of those paths unless the endpoint is on localhost or a private network (judged by host, not by provider name). If the config can't be read, external sends are refused. |
| Untrusted specs and makefiles | A spec that runs commands, reads files or env vars, or fetches URLs must be trusted first (path + content hash). Non-interactive runs abort without `--trust`. `make` `run:` commands use the same gate. |
| Secrets in prompts | `run` hard-blocks HIGH/CRITICAL secret findings before any provider call unless `--allow-secrets`; `--redact-secrets` replaces them instead. |
| Context sources | `cmd` is an allowlist of read-only tools with no shell; `url` is HTTPS-only with DNS-rebinding and private-IP protection; `file`/`glob` stay inside the spec directory; credential-like env vars are refused. |
| Credentials | Keyring, environment variables, or `ref:` pointers to 1Password, AWS SSM, GCP Secret Manager or Azure Key Vault. Plaintext keys in `providers.yaml` trigger a warning. |
| Run history | Metadata and content hashes only. Prompt and response bodies are stored only if you opt in, and are redacted. Files are `0600`. |
| Git gates | `--require-clean` treats "can't check" (no git, not a repo) as dirty. `--base-ref` values that look like options are rejected. |

> **Scanner scope:** `scan` is a regex/heuristic tripwire with Unicode normalization (NFKC). It catches obvious prompt-injection vocabulary, hardcoded secrets, unsafe agent permission patterns, split/multiline overrides, HTML and block-comment smuggling, base64-encoded payloads (≥40 chars, >70% printable), and fullwidth Unicode obfuscation. It does **not** catch within-word character splits, non-NFKC Unicode homoglyphs (e.g. Turkish ı), synonym substitution, or indirect reference attacks. See `tests/test_scanner_adversarial.py` for a full list of documented detection gaps.

> **Custom rule safety:** patterns loaded from `.promptgenie.yaml` `custom_rules` or registry-installed rule packs are validated at load time for syntax errors and nested quantifiers (`(a+)+`, `(\w+)*`, etc.) — the primary cause of catastrophic backtracking (ReDoS). Invalid or dangerous patterns are rejected with a clear error before they reach the scanner.

Report vulnerabilities privately as described in [SECURITY.md](https://github.com/mylesagnew/promptgenie/blob/main/SECURITY.md#reporting-a-vulnerability), not in public issues.

---

## Demo

**Generate a structured, scored prompt:**

```
$ promptgenie generate "review this repo for security issues" --target claude-code

╭─ Generated Prompt  target: claude-code  template: agentic-task  mode: standard ─╮
│ # Prompt for Claude Code                                                         │
│                                                                                  │
│ ## Objective                                                                     │
│ review this repo for security issues                                             │
│                                                                                  │
│ ## Scope                                                                         │
│ Work only within the explicitly listed files or directories.                     │
│ Do not modify files outside this scope without asking first.                     │
│                                                                                  │
│ ## Stop Conditions                                                               │
│ Stop and ask for approval if:                                                    │
│ - Any file outside the defined scope needs to be modified                        │
│ - A new dependency would be added                                                │
│ - A database schema change is required                                           │
│ - Tests fail and the fix is non-obvious                                          │
│ - The task would require a deployment                                            │
│                                                                                  │
│ ## Output Format                                                                 │
│ Show diffs for each changed file.                                                │
│ Run tests and report results.                                                    │
│ Summarise what changed and why.                                                  │
│                                                                                  │
│ ## Acceptance Criteria                                                           │
│ Done when all objectives are met, output matches the requested format,           │
│ and no forbidden actions were taken.                                             │
╰──────────────────────────────────────────────────────────────────────────────────╯
╭──────────────────────── Prompt Quality Score ──────────────────────────────────╮
│                                                                                │
│   Target Fit            83    Task Clarity          90                         │
│   Context Sufficiency   75    Output Contract       90                         │
│   Safety Controls       82    Token Efficiency      95                         │
│   Testability           90                                                     │
│                                                                                │
│   Overall           86/100   Token estimate        150                         │
│                                                                                │
╰────────────────────────────────────────────────────────────────────────────────╯
```

**Scan a prompt for static prompt-risk patterns:**

```
$ promptgenie scan examples/auth-refactor.md

╭──────────── Security Scan  Risk: HIGH  examples/auth-refactor.md ────────────╮
│ [HIGH] [PERM_006] Unrestricted package installation.                         │
│   → Restrict agent permissions to minimum required scope.                    │
│     Add explicit approval gates.                                             │
╰──────────────────────────────────────────────────────────────────────────────╯
```

**Lint a prompt for quality issues:**

```
$ promptgenie lint examples/auth-refactor.md

╭────────────── Lint Results  80/100  examples/auth-refactor.md ───────────────╮
│ [HIGH] [AGENT_004] Allows unrestricted package installation.                 │
│   → Add explicit constraints and approval gates.                             │
╰──────────────────────────────────────────────────────────────────────────────╯
```

`promptgenie validate --all` checks every built-in and project profile, template and context pack. Errors exit 1, warnings exit 0.

---

## Target profiles

| ID | Name | Category |
|---|---|---|
| `claude` | Claude | General assistant |
| `claude-code` | Claude Code | Agentic coding |
| `chatgpt` | ChatGPT | General assistant |
| `cursor` | Cursor | IDE coding |
| `gemini` | Gemini | General assistant / multimodal |
| `hermes` | NousResearch Hermes | General assistant |

Each profile defines required sections, forbidden patterns, stop conditions, security controls and a default output format (`promptgenie/profiles/*.yaml`). More profiles (GPT-4o, Mistral, Llama 3, GitHub Copilot) are available as registry packs: `promptgenie pack list`.

## Templates

| ID | Name | Category |
|---|---|---|
| `agentic-task` | Agentic Task Brief | Coding |
| `threat-model` | Threat Model | Security |
| `secure-code-review` | Secure Code Review | Security |
| `soc-triage` | SOC Alert Triage | Security operations |
| `pentest` | Penetration Test Plan | Security |
| `iac-review` | IaC Security Review | Security |
| `prompt-injection-test` | Prompt Injection Test Suite | Security |

Stored in `promptgenie/templates/*.yaml`.

---

## Quality Score

Every generated prompt is scored across 7 dimensions:

| Dimension | What it measures |
|---|---|
| Target Fit | Required sections present for the target tool |
| Task Clarity | Absence of vague verbs and ambiguous framing |
| Context Sufficiency | Enough context for the model to act without guessing |
| Output Contract | Output format explicitly defined |
| Safety Controls | Stop conditions, forbidden actions, constraints present |
| Token Efficiency | Prompt length relative to complexity |
| Testability | Acceptance criteria or success definition present |

Score of 80+ is considered production-ready. Below 60 triggers lint warnings automatically.

> **Score note:** quality scores are local heuristic estimates based on structural markers (sections present, vague words, length, output format signals). They are not an objective measurement of prompt effectiveness — treat them as a relative hygiene signal, not a grade.

---

## Documentation

| Doc | What's in it |
|---|---|
| [docs/commands.md](https://github.com/mylesagnew/promptgenie/blob/main/docs/commands.md) | Every command, flag and example |
| [docs/configuration.md](https://github.com/mylesagnew/promptgenie/blob/main/docs/configuration.md) | `.promptgenie.yaml`: rules, allowlists, routing, security settings |
| [docs/architecture.md](https://github.com/mylesagnew/promptgenie/blob/main/docs/architecture.md) | Code layout, workspace schema, event model |
| [docs/deployment.md](https://github.com/mylesagnew/promptgenie/blob/main/docs/deployment.md) | Docker image and the optional HTTP API |
| [docs/registry-design.md](https://github.com/mylesagnew/promptgenie/blob/main/docs/registry-design.md) | Signed prompt registry design |
| [SECURITY.md](https://github.com/mylesagnew/promptgenie/blob/main/SECURITY.md) · [THREAT_MODEL.md](https://github.com/mylesagnew/promptgenie/blob/main/THREAT_MODEL.md) | Security policy, model and controls |
| [CHANGELOG.md](https://github.com/mylesagnew/promptgenie/blob/main/CHANGELOG.md) · [ROADMAP.md](https://github.com/mylesagnew/promptgenie/blob/main/ROADMAP.md) | History and plans |

---

## Development

Dependencies are locked in `uv.lock`. With [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/mylesagnew/promptgenie.git
cd promptgenie
uv sync --extra dev --extra benchmark --extra tui --extra service
```

Run the same checks CI runs before opening a pull request:

```bash
uv run pytest tests/ --cov=promptgenie                               # tests + coverage gate (85%)
uv run ruff check promptgenie/ promptgenie_service/ tests/           # lint
uv run ruff format --check promptgenie/ promptgenie_service/ tests/  # formatting
uv run mypy promptgenie promptgenie_service                          # types
uv run bandit -r promptgenie/ promptgenie_service/ -ll -q            # static security
uv run pip-audit --skip-editable --progress-spinner off              # dependency CVEs
```

CI (`.github/workflows/ci.yml`) also runs gitleaks over full history, a version-drift check across `pyproject.toml`/`CHANGELOG.md`/`SECURITY.md`, the VS Code extension build and tests, and a wheel build plus smoke test. CodeQL and OpenSSF Scorecard run separately. All actions are pinned to commit SHAs.

**Releasing** (maintainers only):
1. Update `version` in `pyproject.toml` and add a `[X.Y.Z]` entry to `CHANGELOG.md`.
2. Run `uv lock` to update the lockfile.
3. Commit, push to `main`, then push a semver tag: `git tag vX.Y.Z && git push origin vX.Y.Z`.
4. The `release.yml` workflow runs the full gate, builds, publishes to PyPI via Trusted Publishing, generates GitHub artifact attestations, generates a CycloneDX SBOM, and creates a GitHub Release — all without a stored API token.

> **One-time setup required:** Create a `release` protected environment in GitHub Settings → Environments (add required reviewer). Configure a PyPI Trusted Publisher for this repo pointing at `.github/workflows/release.yml`.

See [CONTRIBUTING.md](https://github.com/mylesagnew/promptgenie/blob/main/CONTRIBUTING.md) for the contributor guide, rule authoring and the profile/template schema.

---

## Roadmap

Shipped: generation, linting, scanning, policy gates, PromptSpec run engine, evaluation and regression gates, TUI, plugin SDK, formatter, task runner and signed registry. Next up (Phase 6): SSO/OIDC registry login, a team policy server, remote eval runners and more for the VS Code extension. Details are in **[ROADMAP.md](https://github.com/mylesagnew/promptgenie/blob/main/ROADMAP.md)** and per-release notes in **[CHANGELOG.md](https://github.com/mylesagnew/promptgenie/blob/main/CHANGELOG.md)**.

---

## License

[MIT](https://github.com/mylesagnew/promptgenie/blob/main/LICENSE) © 2026 Myles Agnew
