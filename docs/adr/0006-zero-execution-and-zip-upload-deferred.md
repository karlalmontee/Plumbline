# ADR-0006: Never execute imported repository code and defer ZIP upload

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** Plumbline maintainers
- **Spec reference:** Section 11 of `docs/spec/RepoPilot_v2_Spec.txt`

## Context

Plumbline accepts arbitrary public GitHub repository URLs from untrusted users and runs on a single-container backend without per-repo microVM sandboxing. Importing a repository via `pip install`, `npm install`, `pytest`, or unhardened `git clone` (which can execute hooks, `fsmonitor`, or `.gitattributes` clean/smudge filters) would allow trivial remote code execution (RCE). Similarly, accepting arbitrary ZIP uploads introduces zip-bomb, path-slip, and unpinned-provenance attack surface without a clear commit SHA.

## Decision

1. **Zero execution of imported code:** Plumbline never runs Python, Node, shell scripts, build tools, or tests from any indexed repository. The only external binary invoked during indexing is `git`, executed with an isolated minimal environment (`GIT_CONFIG_NOSYSTEM=1`, empty `GIT_CONFIG_GLOBAL`, `GIT_ATTR_NOSYSTEM=1`, `GIT_ALLOW_PROTOCOL=https`, `GIT_LFS_SKIP_SMUDGE=1`) and explicit `-c` overrides (`core.hooksPath=<empty>`, `core.fsmonitor=false`, `core.symlinks=false`, `submodule.recurse=false`, `http.followRedirects=false`).
2. **Hardened URL & filesystem boundaries:** Only public `https://github.com/<owner>/<repo>` URLs resolving to public IP addresses are accepted by the API; symlinks escaping the snapshot root, binaries, generated files, and secret files (`.env`, `*.pem`, `*.key`, `id_rsa`) are skipped before reading; all persisted and returned text is scrubbed by `redact()`.
3. **ZIP upload deferred:** Arbitrary archive uploads are explicitly out of scope for v1.0. Local directories can be indexed offline via the CLI (`repopilot index <dir>`).

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
| --- | --- | --- | --- |
| Run `pyright`/`tsc` inside ephemeral Docker/Firecracker sandboxes | Richer type-based call resolution | Requires nested container orchestration or paid VM infrastructure; cannot run on free single-container hosts | Violates single-container free-tier constraint (ADR-0001). |
| Support ZIP file uploads in the Web UI | Works for private/offline repos in browser | Zip-slip/zip-bomb risks, large multipart uploads, no commit SHA provenance | Deferred; CLI local-directory indexing covers offline use safely. |

## Consequences

- **Positive:** Eliminates RCE via repository ingestion; verifiable with an automated zero-exec invariant test; safe for single-container deployment.
- **Negative:** Static analysis cannot observe runtime-only registrations, dynamically generated code, or third-party package types installed only at runtime.
- **Follow-ups:** Maintain `docs/threat-model.md` and run `pip-audit` / `npm audit` before every release.

## Evidence

- Threat model and audit record: `docs/threat-model.md`.
- Zero-execution indexing invariant test: `apps/api/tests/test_zero_exec_indexing.py` (proves only hardened `git` runs during indexing of a hostile repo).
- Red-team prompt-injection & secret-leakage suite: `apps/api/tests/test_security_redteam.py`, `apps/api/tests/test_secrets.py`, `apps/api/tests/test_url_validator.py`, `apps/api/tests/test_fetcher.py` (`188 passed`).
