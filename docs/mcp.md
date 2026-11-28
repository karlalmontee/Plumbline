# Plumbline MCP Server (Claude Code Setup)

Plumbline exposes a **strictly read-only** [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server built with the official Python MCP SDK (`mcp`). It opens your indexed SQLite database in read-only mode (`?mode=ro` + `PRAGMA query_only = ON`) and never modifies your database or repository files.

## Exposed Tools

| Tool | Read-Only | Purpose |
| --- | --- | --- |
| `search_symbol` | Yes | Search indexed symbols and chunks by identifier or natural-language query. |
| `get_callers` | Yes | Return reverse `CALLS` / `REFERENCES` / `ROUTES_TO` edges targeting a `symbol_id` or qualified `symbol`. |
| `impact` | Yes | Run 5-tier change-impact analysis (`direct_reference`, `import_dependency`, `type_relation`, `heuristic_reference`, `historical_co_change`) for a symbol or file path. |
| `ask` | Yes | Investigate an architecture question via `InvestigatorAgent` and verify every claim and citation via `ClaimVerifier`. |

## Prerequisites

1. Install Plumbline in `apps/api`:

   ```bash
   cd apps/api
   pip install -e .
   ```

2. Index a repository into a local SQLite database:

   ```bash
   repopilot index https://github.com/pallets/flask --ref 3.1.0 --db /path/to/plumbline.db
   # or index a local checkout / fixture offline:
   repopilot index fixtures/py_basic --db /path/to/plumbline.db
   ```

## Copy-Paste Setup for Claude Code

### Option A: `claude mcp add` CLI (recommended)

```bash
claude mcp add plumbline \
  -e GEMINI_API_KEY="your-gemini-api-key" \
  -- repopilot mcp --db /absolute/path/to/plumbline.db
```

For offline / deterministic testing without a Gemini API key:

```bash
claude mcp add plumbline \
  -- repopilot mcp --db /absolute/path/to/plumbline.db --provider mock --snapshot /absolute/path/to/repo
```

### Option B: Project `.mcp.json`

Add a `.mcp.json` file at your project root:

```json
{
  "mcpServers": {
    "plumbline": {
      "command": "repopilot",
      "args": [
        "mcp",
        "--db",
        "/absolute/path/to/plumbline.db"
      ],
      "env": {
        "GEMINI_API_KEY": "${GEMINI_API_KEY}"
      }
    }
  }
}
```

If you prefer invoking via Python inside a virtual environment:

```json
{
  "mcpServers": {
    "plumbline": {
      "command": "/absolute/path/to/apps/api/.venv/bin/python",
      "args": [
        "-m",
        "plumbline.mcp",
        "--db",
        "/absolute/path/to/plumbline.db"
      ],
      "env": {
        "GEMINI_API_KEY": "${GEMINI_API_KEY}"
      }
    }
  }
}
```

## Verify in Claude Code

After adding the server, run `/mcp` in Claude Code to confirm `plumbline` is connected and exposes the 4 read-only tools (`search_symbol`, `get_callers`, `impact`, `ask`).
