# Plumbline Threat Model

**Core assumption:** Every imported repository is hostile. Plumbline treats repository contents strictly as untrusted data and never executes imported code.

---

## 1. Assets

| Asset | Sensitivity | Location |
| --- | --- | --- |
| Server credentials (`GEMINI_API_KEY`, deployment secrets) | Critical | Server process environment (never persisted or echoed) |
| Host filesystem & network | Critical | Container / local machine running API, CLI, or MCP server |
| Indexed SQLite database (`.plumbline/plumbline.db`) | Medium | Local volume or container storage |
| Repository source snapshots | Untrusted / Temporary | Private `tempfile.mkdtemp` directory deleted after indexing |
| Claim/citation verification integrity | High | `ClaimVerifier`, SQLite `revisions`/`files`/`symbols`/`edges` |

---

## 2. Trust Boundaries

1. **Client -> HTTP API / CLI / MCP Server:**
   - User-supplied repository URLs, git refs, file span paths, questions, and query parameters are untrusted.
   - MCP server exposes strictly read-only tools (`search_symbol`, `get_callers`, `impact`, `ask`) over `?mode=ro` + `PRAGMA query_only = ON`.
2. **Plumbline -> External Git Remote (GitHub):**
   - Remote git servers and repository contents (`.gitattributes`, `.gitmodules`, symlinks, hooks, oversized blobs) are untrusted.
3. **Plumbline -> Host Filesystem (Snapshot Scanner & Span Reader):**
   - File paths, symlinks, binary files, generated files, and secret files inside checked-out snapshots are untrusted.
4. **Repository Data -> LLM (`InvestigatorAgent`) -> User (`ClaimVerifier`):**
   - Source code, comments, docstrings, and READMEs may contain prompt-injection payloads or accidentally committed credentials.
   - Model outputs are untrusted until parsed against the strict `StructuredAnswer` Pydantic schema and verified against the pinned revision by `ClaimVerifier`.

---

## 3. Attacks & Mitigations

| Attack Vector | Mitigation | Verification / Test |
| --- | --- | --- |
| **Arbitrary code execution during indexing** (`setup.py`, `conftest.py`, `package.json` lifecycle scripts, git hooks, `.gitattributes` clean/smudge filters, `fsmonitor`) | Zero execution policy: only Tree-sitter static parsing runs on source files. `git` runs with empty `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_ATTR_NOSYSTEM=1`, `core.hooksPath=<empty>`, `core.fsmonitor=false`, `core.symlinks=false`, `submodule.recurse=false`, `GIT_LFS_SKIP_SMUDGE=1`. | `tests/test_zero_exec_indexing.py`, `tests/test_fetcher.py` |
| **SSRF / private network / non-HTTPS git fetch** (`file://`, `ssh://`, `http://127.0.0.1`, `169.254.169.254`, redirects) | `validate_repo_url` enforces `https://github.com/<owner>/<repo>` allowlist; `ensure_public_resolution` rejects loopback, private, link-local, and reserved IPs; `GIT_ALLOW_PROTOCOL=https` + `http.followRedirects=false`. | `tests/test_url_validator.py`, `tests/test_fetcher.py` |
| **Path traversal & symlink escape** (`../../etc/passwd`, symlinks pointing outside snapshot) | `core.symlinks=false` on checkout; `scanner.py` rejects symlinks escaping snapshot root; `/files/span` and `read_span` reject leading `/`, `\`, and `..` segments and check `candidate.is_relative_to(resolved_root)`. | `tests/test_scanner.py`, `tests/test_security_redteam.py` |
| **Resource exhaustion / DoS** (repo bombs, huge files, many files, infinite loops, IP-flood OOM) | `FetchLimits` (`MAX_REPO_MB=200`, `FETCH_TIMEOUT_SECONDS=120`); `ScanLimits` (`max_files=10_000`, `max_file_bytes=1 MiB`, `max_total_bytes=50 MiB`); single-worker `IndexingService`; `InvestigatorConfig` (`max_tool_calls=8`, `token_budget=12_000`); `InMemoryRateLimiter` on `/ask` (`ASK_RATE_LIMIT_MAX=20` / `60s`, `max_tracked_keys=10_000` with stale-key eviction). | `tests/test_fetcher.py`, `tests/test_zero_exec_indexing.py`, `tests/test_ask_endpoint.py` |
| **Secret leakage** (`.env`, private keys, API tokens in code/docstrings/signatures/logs/traces) | `is_secret_file` skips `.env`, `*.pem`, `*.key`, `id_rsa`, etc. before reading; `redact()` scrubs AWS/GitHub/Google/OpenAI/Slack/PEM/Bearer tokens before persistence, tool output, model context, API responses, and log output (`install_secret_log_filter`). | `tests/test_secrets.py`, `tests/test_security_redteam.py` |
| **Prompt injection** (hostile instructions in README/comments/code trying to override rules or invoke non-existent tools) | Tool outputs are wrapped in `<untrusted_repo_data>` tags with nested tag escaping; toolbox exposes only 5 fixed read-only tools pinned to one revision; `ClaimVerifier` independently verifies every file path, line span, identifier, and graph edge. | `tests/test_security_redteam.py` |
| **MCP server mutation** | MCP server opens SQLite with `?mode=ro` + `PRAGMA query_only = ON`, builds lexical FTS in `:memory:`, and keeps investigator traces in memory. All 4 tools carry `read_only_hint=True, destructive_hint=False`. | `tests/test_mcp.py` |

---

## 4. Limits & Rate Limits Summary

- **Fetch limits (`FetchLimits`):** `200 MiB` max checkout size, `120s` wall-clock timeout per fetch, `--depth=1 --no-tags --no-recurse-submodules`.
- **Scan limits (`ScanLimits`):** `10,000` files max, `1 MiB` per file max, `50 MiB` total scanned bytes max; skips binaries, generated files, vendor/build directories, and secret files.
- **API `/ask` rate limit (`InMemoryRateLimiter`):** `20` requests / `60s` per client IP (`ASK_RATE_LIMIT_MAX`, `ASK_RATE_LIMIT_WINDOW_SECONDS`), bounded to `10,000` tracked keys in memory.
- **Agent budgets (`InvestigatorConfig`):** max `8` tool calls and `12,000` tokens per investigation; `read_span` capped at `120` lines; `/files/span` capped at `240` lines; `impact` depth clamped to `1..6`.

---

## 5. Dependency Audit Record (Step 49)

### Python (`pip-audit`)
- Initial run flagged only packaging tools (`pip 24.0`, `setuptools 78.1.0`) and **0 vulnerabilities** in Plumbline's application dependencies.
- Upgraded `pip` to `26.3` and `setuptools` to `84.2.1` in `.venv`.
- Post-upgrade `pip-audit`: **No known vulnerabilities found** (note: optional CPU-only `torch 2.15.0+cpu` wheel is skipped by `pip-audit` because it is hosted on PyTorch's CPU index rather than PyPI).

### Frontend (`npm audit` in `apps/web`)
- `npm audit --omit=dev` (production dependencies): `postcss <=8.5.22` (high, bundled inside `next@15.x`, fix requires breaking upgrade to `next@16.4.6`). Risk assessment: **Low/Accepted for v1.0** — PostCSS runs only at build time on Plumbline's own Tailwind CSS; Plumbline never compiles untrusted user CSS or source maps.
- `npm audit` (dev-only dependencies): `@vitest/mocker <=4.1.11` (moderate) and `tinypool <=2.1.1` (critical, fix requires breaking upgrade to `vitest@5.1.2`). Risk assessment: **Low/Accepted for v1.0** — dev-only test runner, never bundled or executed in production.
