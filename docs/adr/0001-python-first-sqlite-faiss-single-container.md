# ADR-0001: Python first; SQLite (FTS5) + FAISS in one container; no accounts; GitHub URLs only

- **Status:** Accepted
- **Date:** 2026-11-21
- **Deciders:** Karl Almonte
- **Spec reference:** sections 1 (thesis and v1→v2 changes), 2 (scope), 3 (architecture),
  11 (security model), 15 (deployment)

## Context

Plumbline is a portfolio project built by one person, hosted on free tiers, and judged on whether it
is **finished, measured and honest**. The spec's governing principle: *a smaller project that is
finished, measured and honest about its failures beats a larger one that is not.*

Forces:

- **Scope.** Supporting several languages at once doubles parser, resolver and benchmark work before
  the evaluation harness exists to tell us whether any of it is good.
- **Hosting.** Free hosts give one small container, often with ephemeral disk and sleep-on-idle.
  Managed Postgres and separate vector databases add services, cost and cold starts.
- **Security.** Every analysed repository is hostile input. Accounts, private repositories and ZIP
  uploads each add a large attack surface (credential storage, path traversal, archive bombs,
  symlinks) that is not needed to show the core idea.
- **Retrieval needs.** The product needs lexical search (identifiers matter in code) and vector
  search, plus a typed graph. It does not need multi-writer concurrency.

## Decision

1. **Python first.** The MVP parses and resolves Python only. TypeScript/JavaScript support starts
   only after the evaluation harness (milestone M4) exists, so it can be measured per language.
2. **One container, one SQLite file, one FAISS index.** SQLite holds the relational model and the
   FTS5 BM25 index; FAISS holds chunk embeddings, cached by chunk hash + model name. NetworkX
   graphs are built in memory from SQLite. Parsing, graph, health metrics and keyword search never
   need an LLM.
3. **No accounts.** No sign-up, login, sessions or per-user data. Abuse is handled with per-IP rate
   limits, an indexing queue and quotas.
4. **Public GitHub URLs only.** Input is a validated `https://github.com/<owner>/<repo>` URL (host
   allowlist configurable through `ALLOWED_HOSTS`). No private repositories, no ZIP upload.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Python + TypeScript from day one | Broader demo | Doubles parser/resolver work before anything is measured | Scope creep is the top project risk |
| Postgres / Supabase + pgvector | Concurrency, managed backups | Extra service, network hop, free-tier limits, more config | Not needed for read-heavy single-node use |
| Dedicated vector DB (Qdrant, Weaviate, ...) | Filtering, scaling | Another service to host and secure | FAISS in-process is enough at this size |
| Elasticsearch / OpenSearch for BM25 | Mature lexical search | Heavy memory footprint; does not fit free tiers | FTS5 ships inside SQLite |
| User accounts + private repos | Real-world usefulness | Credential handling, larger attack surface, privacy obligations | Deferred; needs its own threat model |
| ZIP upload | Works without GitHub | Path traversal, zip bombs, symlink escapes | Deferred (see ADR-0006) |

## Consequences

- **Positive:** a single deployable unit; the whole index for a revision is two files that can be
  rebuilt from a static bundle on start; trivial local setup; fewer secrets to manage; a small
  attack surface.
- **Negative:** no horizontal scaling; SQLite allows one writer at a time, so indexing jobs are
  queued; FAISS lives in memory, which bounds repository size; only public GitHub repositories can
  be analysed.
- **Follow-ups:** hard limits on repository size, file count and file size (`MAX_REPO_MB`,
  `MAX_FILES`, `MAX_FILE_MB`); a curated list of pre-indexed repositories; revisit storage if
  measured index size or latency on the target host makes it necessary.

## Evidence

No measurements exist yet; this decision is made from constraints, not results. It would be revisited
if the operations metrics planned in spec section 10 (index time, p50/p95 latency, peak memory on
the target host) show SQLite or in-memory FAISS cannot meet the limits we set.
