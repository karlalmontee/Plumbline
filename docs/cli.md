# Plumbline / RepoPilot CLI

The `repopilot` (alias: `plumbline`) command-line interface runs Plumbline's ingestion, graph, impact, diff, and verified Q&A services directly against a local SQLite database — **no HTTP server required**.

## Installation

From `apps/api`:

```bash
pip install -e .
```

Both `repopilot` and `plumbline` console entrypoints are installed.

## Database Location

By default, commands store and read indexed revisions in `.plumbline/plumbline.db`.
Override this per command with `--db <path>` or via the `PLUMBLINE_DB` environment variable.

## Commands

### 1. `repopilot index <target>`

Index a public GitHub repository URL or a local directory path (e.g. a local checkout or test fixture):

```bash
# Public GitHub repository (shallow, commit-pinned, read-only)
repopilot index https://github.com/pallets/flask --ref 3.1.0

# Local directory (offline)
repopilot index fixtures/py_basic --db /tmp/plumbline.db
```

Options:
- `--ref <ref>`: Git branch, tag, or commit SHA (remote URLs).
- `--commit-sha <40-hex>`: Explicit commit SHA override for non-git local snapshots.
- `--db <path>`: SQLite database path.
- `--json`: Emit structured JSON.

### 2. `repopilot health`

Report import cycles, module coupling/instability, Stable Dependencies Principle (SDP) flags, and entry points:

```bash
repopilot health
repopilot health --revision 1 --json
```

### 3. `repopilot impact`

Run 5-tier change-impact analysis (`direct_reference`, `import_dependency`, `type_relation`, `heuristic_reference`, `historical_co_change`) for a symbol or file:

```bash
repopilot impact --symbol pkg.utils.add --depth 2
repopilot impact --path pkg/utils.py --depth 3 --json
```

### 4. `repopilot diff`

Compute a deterministic, zero-LLM architectural diff between two indexed revisions:

```bash
repopilot diff --base 1 --head 2
repopilot diff --base 1 --head 2 --json
```

### 5. `repopilot ask <question>`

Investigate an architectural question with `InvestigatorAgent` and verify every claim and citation with `ClaimVerifier`:

```bash
# Using Gemini (requires GEMINI_API_KEY)
export GEMINI_API_KEY=your-key
repopilot ask "How does AuthService.login authenticate users?"

# Deterministic offline mode (no API key or network required)
repopilot ask "How does AuthService.login authenticate users?" --provider mock --snapshot fixtures/py_basic
```

Options:
- `--revision, -r <id>`: Revision ID (defaults to latest `ready` revision).
- `--provider <auto|gemini|mock>`: LLM provider selection (`auto` requires `GEMINI_API_KEY`; `mock` runs the offline deterministic tool-using provider).
- `--model <name>`: Optional Gemini model override.
- `--snapshot <dir>`: Optional local snapshot directory for exact source-line verification.
- `--no-cache`: Bypass the SQLite answer cache.
- `--json`: Emit structured JSON.

### 6. Evaluation & Demo Utilities

The CLI also includes reproducible evaluation and static demo export commands:

- `repopilot eval --config <naive|lexical|vector|hybrid|hybrid_graph|all>`
- `repopilot ablation`
- `repopilot eval-answers --split test --provider <auto|gemini|mock>`
- `repopilot eval-impact --repo-path <path> --commit-sha <sha>`
- `repopilot export-demo`
