# Plumbline v1.0.0 Release Notes

**Tag:** `v1.0.0`  
**Theme:** *Codebase answers you can verify.*

Plumbline v1.0.0 is the first complete release of the read-only architecture investigator for unfamiliar Python and TypeScript/JavaScript repositories.

---

## Highlights

### 1. Commit-Pinned, Zero-Execution Ingestion & Parsing
- Hardened shallow read-only `git` fetcher (`apps/api/src/plumbline/ingest/fetcher.py`) with URL/SSRF allowlist, public IP resolution check, disabled hooks/fsmonitor/symlinks/submodules, and size/time limits (`200 MiB`, `120s`).
- Deterministic snapshot scanner (`scanner.py`) with file/byte caps, binary/generated/vendor/secret skipping, and regex + entropy secret redaction (`security/secrets.py`).
- Static Tree-sitter parsers for **Python**, **TypeScript**, and **JavaScript** (`parser/python_parser.py`, `parser/typescript_parser.py`, `parser/ts_imports.py`) with `tsconfig.json` `baseUrl`/`paths` and barrel re-export resolution.
- Deterministic multi-step `CallResolver` (`resolver/calls.py`) emitting explicit edge provenance (`origin`, `resolution_method`, `confidence`, and 1-based evidence spans).

### 2. Structural Graph, Health, 5-Tier Impact & Revision Diff
- **Architecture Health** (`graph/health.py`): import cycle detection (SCC + shortest cycle), module/package coupling and instability (`I`), Stable Dependencies Principle (SDP) flags, hotspots, and entry points.
- **5-Tier Change-Impact Analysis** (`graph/impact.py`): strictly separated tiers (`direct_reference`, `import_dependency`, `type_relation`, `heuristic_reference`, and visually distinct `historical_co_change`), bounded depth `1..6`, and explicit static-analysis completeness caveat.
- **Architectural Revision Diff** (`graph/diff.py`, `GET /api/diff?base=&head=`): deterministic, zero-LLM diff of added/removed modules, edge deltas by type, new/resolved cycles, coupling shifts, and entry-point changes.

### 3. Hybrid + Graph Retrieval, Bounded Agent & Deterministic Verifier
- **Hybrid + Graph Retriever** (`search/hybrid.py`): identifier-aware SQLite FTS5 BM25 + FAISS (`bge-small-en-v1.5`) via Reciprocal Rank Fusion + structural graph expansion (ADR-0003).
- **Bounded InvestigatorAgent** (`agent/investigator.py`, `agent/tools.py`): 5 read-only tools (`search_symbol`, `get_callers`, `get_callees`, `read_span`, `expand_graph`), `<untrusted_repo_data>` wrapping, hard call (`8`) and token (`12,000`) budgets, and SQLite answer caching keyed on `(commit_sha, question, model, config_hash)`.
- **Deterministic ClaimVerifier** (`verifier/claims.py`): verifies revision SHA, file existence, 1-based line spans, named identifiers, structural graph edges, and secret hygiene; assigns `verified`, `partial`, `inference`, `unverified`, or `not_found`.

### 4. Interfaces & Deployment
- **Minimalist Web UI** (`apps/web`): Next.js 15 + React 19 + Tailwind CSS + React Flow graph explorer (with accessible textual list view), pinned code viewer, Ask panel (unverified claims collapsed by default), Impact, Health, Diff, **Static Demo Mode** (`public/demo/`, explicitly labeled `Measured` vs. `Illustrative`), and automatic **Backend Waking Up** banner with one-click Demo Mode fallback.
- **Typer CLI** (`repopilot` / `plumbline`, `docs/cli.md`): `index`, `health`, `impact`, `diff`, `ask`, `mcp`, `pr-comment`, `eval`, `ablation`, `eval-answers`, `eval-impact`, `export-demo` — runs end-to-end without the HTTP server.
- **Read-Only MCP Server** (`plumbline.mcp`, `docs/mcp.md`): official Python MCP SDK (`mcp 2.3.0`) exposing `search_symbol`, `get_callers`, `impact`, and `ask` over `?mode=ro` + `PRAGMA query_only = ON` with copy-paste Claude Code setup.
- **Optional GitHub Action** (`.github/actions/plumbline-pr-blast-radius/action.yml`, `docs/github-action.md`): zero-LLM PR blast-radius and architectural diff comment with `--dry-run` default.
- **Docker & Cloud Deployment** (`apps/api/Dockerfile`, `render.yaml`, `scripts/smoke_test.py`, `docs/deployment.md`): `/health` + `/ready` (checking `db` and `index`), non-root slim image sized for Render's 512 MB free tier.

---

## Measured Evaluation Summary

All numbers come from checked-in artifacts under `eval/results/`:
- **Retrieval Ablation (`eval/results/ablation_dev.md`, `eval/results/heldout/ablation_test.md`):** Hybrid + Graph (`bge-small`) achieved Dev File MRR `0.8750` (`N=8`) vs. Naive `0.6146`, and Held-out Test File MRR `1.0000` (`N=3`) vs. Naive `0.6667`.
- **Call Resolution (`eval/results/resolution.json`, `eval/results/ts_resolution.json`):** Python `0.9500` P / `0.9500` R (`N=42` sites); TypeScript/JS `1.0000` P / `1.0000` R (`N=13` sites).
- **Answer Verification (`eval/results/answers.md`):** `1.0000` citation precision (`5/5`) and `1.0000` verified-claim rate (`5/5`) on the offline deterministic mock baseline (`N=5`, `human_review_status: not_reviewed`; `0/2` abstention on mock).
- **History Impact Validation (`eval/results/impact.md`):** `39` function-change commits (`204` GT files): `all_structural_union` Micro R `0.0490`, `historical_co_change` Micro R `0.3431` (see `docs/failure-gallery.md` for noise/completeness analysis).
- **Security (`docs/threat-model.md`):** `188/188` security tests passing, `0` leaked secrets, `0` non-git subprocesses during hostile indexing, `0` known Python vulnerabilities via `pip-audit`.

---

## Known Limitations & What's Not in v1.0.0
- Live cloud URLs (Render/Vercel) and a recorded Demo GIF are ready to deploy via `render.yaml` + `apps/web` once connected to your cloud accounts.
- `eval/results/answers.json` is an offline mock baseline (`not_reviewed`); run `repopilot eval-answers --split test --provider gemini` with `GEMINI_API_KEY` for live LLM scoring.
- Static analysis cannot guarantee completeness for dynamic dispatch, reflection, or untyped local-variable method calls.
- Only Python, TypeScript, and JavaScript have AST call resolution; ZIP uploads and user accounts are intentionally out of scope (ADR-0001, ADR-0006).
