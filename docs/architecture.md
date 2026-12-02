# Architecture

How PromptGenie is put together, for contributors and anyone embedding it.
For the security design see [THREAT_MODEL.md](../THREAT_MODEL.md) and
[SECURITY.md](../SECURITY.md).

## Layout

```
promptgenie/
├── cli.py              Click group; registers every command
├── commands/           One module per command: argument parsing, output, exit codes
├── core/               All behaviour; commands are thin wrappers over these
│   ├── generator.py    Prompt builder, quality scoring, token estimates
│   ├── linter.py       Lint rules engine
│   ├── scanner.py      Heuristic security scanner (+ archive handling, ReDoS guard)
│   ├── llm_analyzer.py Opt-in LLM semantic scan, pre-send redaction
│   ├── run_engine.py   PromptSpec execution: vars → context → gates → provider → history
│   ├── context_builder.py  Context sources (file/glob/cmd/url/env/git) and their guards
│   ├── providers.py    Provider adapters, base_url validation, air-gap decision
│   ├── trust.py        Trust-on-first-use store for specs and makefiles
│   ├── policy_engine.py, analyze.py, redactor.py, redteam.py   SecDevOps gates
│   ├── eval_suite.py, evaluator.py, baseline.py                Evaluation/regression
│   ├── registry_*.py   Signed, content-addressable prompt registry (local + OCI)
│   └── events.py, event_bus.py, event_formatters.py            Event model
├── profiles/           Target profiles (YAML)
├── templates/          Built-in templates (YAML)
├── context-packs/      Built-in context packs (YAML)
├── registry/           Built-in pack index + packs
├── schemas/            JSON Schemas: PromptSpec, workspace config
└── renderers/rich.py   Console setup, colour modes, markup escaping
promptgenie_service/    Optional FastAPI adapter over core (see docs/deployment.md)
vscode-extension/       VS Code / Cursor extension (TypeScript)
tests/                  pytest suite (coverage gate in pyproject.toml)
```

Rule of thumb: new behaviour goes in `core/` with a pure function that tests
can call directly; the `commands/` module only parses flags and renders.

## Workspace schema

`.promptgenie.yaml` now has a published JSON Schema at `promptgenie/schemas/workspace.schema.json`. Wire it to VS Code for inline autocomplete and error highlighting:

```json
// .vscode/settings.json
{
  "yaml.schemas": {
    "./promptgenie/schemas/workspace.schema.json": ".promptgenie.yaml"
  }
}
```

Or use the `yaml-language-server` comment that `config init` writes automatically:

```yaml
# yaml-language-server: $schema=https://promptgenie.dev/schemas/workspace.schema.json
$schema: "https://promptgenie.dev/schemas/workspace.schema.json"

workspace:
  name: "my-project"
  team: "platform-eng"
  policy: ".promptgenie-policy.yaml"

defaults:
  provider: anthropic
  model: claude-opus-4-5
  target: claude-code

security:
  airgap: false
  block_secrets: true
```

Validate any config with `promptgenie config validate` — catches unknown keys, type mismatches, invalid enum values, bad `expires` dates, and missing required rule fields:

```bash
# Validate and exit 0/1 (CI-safe)
promptgenie config validate

# Machine-readable output
promptgenie config validate --format json | jq '.errors[]'

# Scaffold a new config with schema pointer pre-wired
promptgenie config init --name "my-project"
```

## Event model

Every observable lifecycle moment in PromptGenie is an `Event` — a frozen, NDJSON-serialisable value object with a typed `EventKind`.

```
EventKind domains
─────────────────────────────────────────────────────
run.*      start · token · warning · error · tool_call · done · dry
lint.*     finding
scan.*     finding
policy.*   pass · violation
diff.*     computed
eval.*     result
ci.*       check
audit.*    write
```

Commands emit events; formatters and subscribers consume them:

```
EventBus  ──subscribe(kind, fn)──► Listener callbacks
          ──subscribe_all(fn)────► Catch-all (audit, telemetry)
          ──emit(event)──────────► dispatches to all matching listeners
          ──emit_to(event, fmt)──► dispatch + format + write in one call
          ──collected / of_kind──► test assertions without stdout mocking
```

Built-in formatters implement the `EventFormatter` protocol (`format(event) → str | None`):

| Formatter | Emits | Suppresses |
|---|---|---|
| `NDJSONFormatter` | all events as JSON lines | — |
| `TokenOnlyFormatter` | `run.token` text only | everything else |
| `RichFormatter` | human-readable Rich markup | `run.token` |
| `SilentFormatter` | nothing | everything |

`run_spec()` accepts `event_bus=` alongside the legacy `on_token=` / `on_event=` callbacks — fully backward-compatible. A subscriber exception never propagates into the run pipeline.

Using the bus from Python:

```python
from promptgenie.core.event_bus import EventBus
from promptgenie.core.event_formatters import NDJSONFormatter
from promptgenie.core.events import Event, EventKind
from promptgenie.core.run_engine import run_spec

bus = EventBus()
tokens: list[str] = []
bus.subscribe(EventKind.RUN_TOKEN, lambda e: tokens.append(e.text))
bus.subscribe_all(lambda e: print(e.to_ndjson()))   # log everything

result = run_spec(spec, dry_run=False, event_bus=bus)
print("".join(tokens))  # assembled response
print(f"Events: {len(bus)}, tokens: {len(bus.of_kind(EventKind.RUN_TOKEN))}")
```
