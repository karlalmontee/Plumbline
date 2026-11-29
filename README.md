# Plumbline

[![CI](https://github.com/karlalmontee/Plumbline/actions/workflows/ci.yml/badge.svg)](https://github.com/karlalmontee/Plumbline/actions/workflows/ci.yml)

**Codebase answers you can verify.**

Plumbline is a read-only architecture investigator for unfamiliar Python and TypeScript/JavaScript repositories. Every analysis is pinned to a 40-character commit SHA, built from a deterministic Tree-sitter code graph, and checked by a zero-LLM `ClaimVerifier` that verifies cited file paths, 1-based inclusive line spans, identifiers, structural edges, and secret hygiene.

---

## Demo

> **[Demo GIF placeholder]** — *Record a short walkthrough of Demo Mode (`/`, `/ask`, `/graph`, `/impact`, `/health`, `/diff`) after deploying to Vercel/Render.*

- **Offline Static Demo Mode (available immediately without running the backend):** Start `apps/web` (or deploy `apps/web` to Vercel) and click **Enter Demo Mode** in the top navigation bar. Demo Mode serves pre-indexed `Measured` artifacts (index, graph, impact, health, verifier checks, eval tables) from `apps/web/public/demo/` alongside clearly labeled `Illustrative` scripted Q&A narratives.
- **Deployment & Live URLs:** See [docs/deployment.md](docs/deployment.md) for Render (`render.yaml`) + Vercel Hobby setup and `scripts/smoke_test.py`.

---

## Architecture

```mermaid
flowchart LR
  User["Web UI / CLI / MCP / PR Action"] --> API["FastAPI & Core Services"]
  API --> Fetch["Hardened Read-Only Git Fetcher (Commit-Pinned SHA)"]
  Fetch --> Scan["Snapshot Scanner (Limits, Secret Skip, Redaction)"]
  Scan --> Parse["Tree-sitter Parsers (Python, TS/JS) + Call Resolver"]
  Parse --> DB["SQLite (FTS5, Symbols, Edges, Chunks, Cache)"]
  DB --> Graph["Graph Engine (Health, Cycles, Impact, Revision Diff)"]
  DB --> Ret["Hybrid Retriever (Identifier BM25 + bge-small + Graph)"]
  Ret --> Agent["Bounded InvestigatorAgent (5 Read-Only Tools)"]
  Agent --> Verifier["Deterministic ClaimVerifier (Paths, Spans, Edges, Secrets)"]
  Verifier --> User
```

---

## Measured Evaluation Results

Every number below is **measured** and linked to its checked-in result artifact under `eval/results/`. No numbers are fabricated or extrapolated.

### 1. Retrieval Ablation (`pallets/flask @ ab8149664182`, `real` embeddings)

| Config | Dev File R@5 (`N=8`) | Dev File MRR (`N=8`) | Dev p50 (ms) | Held-out Test File R@5 (`N=3`) | Held-out Test File MRR (`N=3`) | Source |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A. Naive baseline (40-line, MiniLM) | `0.8750` | `0.6146` | `9.75` | `1.0000` | `0.6667` | `eval/results/ablation_dev.md`, `eval/results/heldout/ablation_test.md` |
| B. Lexical (identifier BM25) | `0.8750` | `0.6823` | `6.22` | `1.0000` | `0.8333` | `eval/results/ablation_dev.md`, `eval/results/heldout/ablation_test.md` |
| C. Vector (`bge-small-en-v1.5`) | `1.0000` | `0.7750` | `22.47` | `1.0000` | `0.6667` | `eval/results/ablation_dev.md`, `eval/results/heldout/ablation_test.md` |
| D. Hybrid (BM25 + Vector RRF) | `0.8750` | `0.8750` | `41.82` | `1.0000` | `1.0000` | `eval/results/ablation_dev.md`, `eval/results/heldout/ablation_test.md` |
| **E. Hybrid + Graph (shipped)** | **`0.8750`** | **`0.8750`** | **`47.62`** | **`1.0000`** | **`1.0000`** | `eval/results/ablation_dev.md`, `eval/results/heldout/ablation_test.md` |
| F. E + Code Embed (`unixcoder-base`) | `0.8750` | `0.8125` | `57.29` | `1.0000` | `1.0000` | `eval/results/ablation_dev.md`, `eval/results/heldout/ablation_test.md` |

### 2. Per-Language Call Resolution & TypeScript Retrieval

| Benchmark | Sample Size | Metric | Value | Source |
| --- | --- | --- | --- | --- |
| Python Call Resolution (`fixtures/py_resolution_bench`) | `N=42` call sites | Precision / Recall | `0.9500` / `0.9500` (`38` TP, `2` FP, `2` FN, `2` TN) | `eval/results/resolution.json` |
| TypeScript/JS Call Resolution (`fixtures/ts_basic`) | `N=13` call sites | Precision / Recall | `1.0000` / `1.0000` (`11` TP, `0` FP, `0` FN, `2` TN) | `eval/results/ts_resolution.json` |
| TypeScript Retrieval (`sindresorhus/ky`, Hybrid + Graph) | `N=5` dev / `N=3` test | File R@5 / MRR | Dev `1.0000` / `1.0000`; Test `1.0000` / `0.8333` | `eval/results/per_language.md` |

### 3. Answer Quality & ClaimVerifier (`pallets/flask @ ab8149664182`, `test` split)

> **Important label:** The checked-in run below used the deterministic **offline mock baseline** (`mock-investigator-v1`, `human_review_status: not_reviewed`). Re-run `repopilot eval-answers --split test --provider gemini` with `GEMINI_API_KEY` for live LLM measurements.

| Metric | Value | Counts (`N=5`: 3 answerable, 2 unanswerable) | Source |
| --- | ---: | --- | --- |
| Citation precision | `1.0000` | `5 / 5` valid citations | `eval/results/answers.md` |
| Verified-claim rate | `1.0000` | `5 / 5` non-abstention claims | `eval/results/answers.md` |
| Unsupported-claim rate | `0.0000` | `0 / 5` (`unverified=0`, `partial=0`) | `eval/results/answers.md` |
| Abstention accuracy (unanswerable) | `0.0000` | `0 / 2` abstained *(offline mock limitation; see Failure 4)* | `eval/results/answers.md` |

### 4. History-Based Impact Validation (`pallets/flask @ ab8149664182`)

Measured across `200` scanned commits, `39` evaluated function-change commits (`204` ground-truth co-changed files), depth `2`, and `500` strictly older co-change training commits (`chronological_holdout_no_leakage`):

| Tier | Commits w/ Preds | Micro Precision | Micro Recall | TP / Pred / GT | Source |
| --- | ---: | ---: | ---: | --- | --- |
| `direct_reference` | `5 / 39` | `0.1000` | `0.0049` | `1 / 10 / 204` | `eval/results/impact.md` |
| `heuristic_reference` | `19 / 39` | `0.1607` | `0.0441` | `9 / 56 / 204` | `eval/results/impact.md` |
| `historical_co_change` | `36 / 39` | `0.1406` | `0.3431` | `70 / 498 / 204` | `eval/results/impact.md` |
| `all_structural_union` (summary) | `27 / 39` | `0.1176` | `0.0490` | `10 / 85 / 204` | `eval/results/impact.md` |

### 5. Security Red-Team & Hardening

| Check | Measured Result | Source |
| --- | --- | --- |
| Security test suite (red-team prompt injection, secret redaction, URL/SSRF validator, hardened git fetcher, read-only MCP, zero-exec indexing) | `188 / 188` passed; `0` planted secrets leaked; `0` non-git subprocesses spawned during hostile repo indexing | `apps/api/tests/test_security_redteam.py`, `apps/api/tests/test_zero_exec_indexing.py`, `docs/threat-model.md` |
| Python dependency audit (`pip-audit`) | `0` known vulnerabilities found *(optional `torch 2.15.0+cpu` skipped by PyPI index)* | `docs/threat-model.md` |
| Frontend dependency audit (`npm audit`) | `2` prod (`postcss` in `next@15.x`), `3` dev-only (`vitest`/`tinypool`); documented with risk assessment | `docs/threat-model.md` |

---

## Quick Start

### 1. Backend API & CLI (`apps/api`)

```bash
cd apps/api
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# Run the CLI directly (no HTTP server required)
repopilot index ../../fixtures/py_basic
repopilot health
repopilot impact --symbol pkg.utils.outer.inner --depth 2
repopilot ask "How does AuthService.login work?" --provider mock --snapshot ../../fixtures/py_basic

# Or start the HTTP API
uvicorn plumbline.api.asgi:app --reload --port 8000
```

### 2. Web UI (`apps/web`)

```bash
cd apps/web
npm install
npm run dev
# Open http://localhost:3000 (or click "Enter Demo Mode" if the API is not running)
```

### 3. Read-Only MCP Server (Claude Code)

```bash
claude mcp add plumbline -- repopilot mcp --db /absolute/path/to/plumbline.db
```

Full guides:
- [CLI usage](docs/cli.md)
- [MCP server & Claude Code setup](docs/mcp.md)
- [Optional GitHub Action for PR blast radius](docs/github-action.md)
- [Docker & free-host deployment](docs/deployment.md)
- [Threat model & security audit](docs/threat-model.md)
- [Failure gallery (6 real eval failures)](docs/failure-gallery.md)
- [Case study draft](docs/case-study.md)
- [v1.0.0 release notes](docs/release-notes-v1.0.0.md)

---

## Architecture Decision Records (ADRs)

- [ADR index](docs/adr/README.md)
- [ADR-0001: Python first; SQLite (FTS5) + FAISS in one container; no accounts; GitHub URLs only](docs/adr/0001-python-first-sqlite-faiss-single-container.md)
- [ADR-0002: Use Tree-sitter plus a deterministic resolution layer instead of an LLM-built graph](docs/adr/0002-treesitter-plus-resolution-layer.md)
- [ADR-0003: Ship Hybrid + Graph Retrieval (`bge-small-en-v1.5` + Identifier-Aware BM25)](docs/adr/0003-hybrid-retrieval-decision.md)
- [ADR-0004: Verify claims deterministically with ClaimVerifier and state clearly what it does and does not prove](docs/adr/0004-claim-verifier-guarantees-and-limits.md)
- [ADR-0005: Pin every analysis to a 40-hex commit SHA and bind citations with 1-based inclusive spans](docs/adr/0005-revision-pinning-and-citation-binding.md)
- [ADR-0006: Never execute imported repository code and defer ZIP upload](docs/adr/0006-zero-execution-and-zip-upload-deferred.md)

---

## Known Limitations

- **Static analysis completeness:** Plumbline never executes repository code, so dynamic dispatch, reflection, monkey-patching, runtime plugins, and untyped local-variable method calls cannot be resolved with 100% certainty (they appear as heuristic `REFERENCES` or are omitted).
- **What `ClaimVerifier` proves:** It proves that every cited file, line span, identifier, and claimed structural edge exists at the pinned commit SHA — not that an LLM's prose explanation is semantically complete.
- **Benchmark sample sizes & mock baseline:** Starter benchmarks are intentionally small (`N=8` dev / `N=3` test answerable on Flask; `N=5` dev / `N=3` test on `ky`), and the checked-in `eval/results/answers.json` is an offline mock baseline (`human_review_status: not_reviewed`).
- **Languages supported:** Python, TypeScript, and JavaScript via Tree-sitter; other languages are scanned as text chunks without AST call resolution.
- **Free-tier hosting:** Render free containers spin down after 15 minutes of inactivity and have ephemeral storage; use Demo Mode during cold starts or attach persistent disk for production use.
