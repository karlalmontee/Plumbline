# ADR-0004: Verify claims deterministically with ClaimVerifier and state clearly what it does and does not prove

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** Plumbline maintainers
- **Spec reference:** Section 8 of `docs/spec/RepoPilot_v2_Spec.txt`

## Context

LLM answers about unfamiliar codebases often mix accurate observations with fabricated file paths, drifted line numbers, nonexistent symbol names, or invented call relationships. Presenting prose answers without mechanical verification hides these errors. Conversely, claiming that a deterministic verifier proves *complete semantic truth* would be dishonest.

## Decision

Require `InvestigatorAgent` to emit structured JSON claims (`StructuredAnswer`: `fact`, `inference`, `not_found`) with pinned citations, referenced identifiers, and optional edge claims. Pass every answer through a deterministic, zero-LLM `ClaimVerifier` that checks:
1. **Revision pinning:** citation commit SHA matches the indexed revision SHA.
2. **File & span validity:** cited file exists in the indexed revision, `1 <= start_line <= end_line <= total_lines`, and the span is non-empty.
3. **Identifier presence:** named identifiers appear in the cited span or indexed symbol table.
4. **Graph-edge backing:** claimed `CALLS` / `IMPORTS` / `EXTENDS` relationships exist in the structural graph (and records their `origin` and `confidence`).
5. **Secret hygiene:** no unredacted secret patterns appear in claims or excerpts.

Each claim receives an explicit status (`verified`, `partial`, `inference`, `unverified`, `not_found`), and the Web UI collapses `unverified` claims by default so ungrounded statements are never presented as proven facts.

### What ClaimVerifier does and does not prove
- **Proves:** Every cited path, line range, identifier, and structural edge physically exists at the exact pinned commit SHA and passes secret-redaction checks.
- **Does NOT prove:** That the model's natural-language interpretation of *why* the code behaves a certain way is semantically complete, or that a cited snippet is relevant to an unanswerable question (as demonstrated by `flask-test-04` and `flask-test-05` in `eval/results/answers.json`).

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
| --- | --- | --- | --- |
| LLM-as-a-judge verification | Can judge semantic relevance | Non-deterministic, adds latency/cost, vulnerable to same hallucinations as the generator | Cannot provide a mechanical, reproducible verification guarantee. |
| Raw Markdown prose with inline links | Simpler prompt and UI | Cannot programmatically verify spans, identifiers, or graph edges | Fails the core thesis ("codebase answers you can verify"). |

## Consequences

- **Positive:** Eliminates fabricated file paths, out-of-bounds line numbers, and non-existent symbols; gives users one-click span inspection pinned to the exact commit.
- **Negative:** Requires strict structured JSON output from the LLM and cannot by itself catch semantically irrelevant citations on unanswerable questions without strong model abstention.
- **Follow-ups:** Evaluate live Gemini abstention accuracy against `eval/benchmarks/flask_questions.yaml` and complete human rubric review in `eval/results/human_rubric_answers.md`.

## Evidence

- Verifier unit & red-team tests: `apps/api/tests/test_claim_verifier.py`, `apps/api/tests/test_security_redteam.py`.
- Offline mock baseline answer evaluation: `eval/results/answers.json` and `eval/results/answers.md` (`5` test questions, `5/5` valid citations, `5/5` verified claims, `0/2` unanswerable abstentions on the offline mock baseline — explicitly labeled `MOCK OFFLINE BASELINE` and `not_reviewed`).
