# Building Plumbline: Codebase Answers You Can Verify

*Case study draft — following the 5-part outline in `docs/spec/RepoPilot_v2_Spec.txt` §17.*

---

## 1. The Problem: Code Chat Tools Cite Lines That Do Not Say What They Claim

Ask a typical "chat with your repo" tool how a framework routes requests or what breaks if you change a helper function, and you will usually get confident prose peppered with inline file paths. Click those citations, and the cracks show immediately:
- The file path was renamed two commits ago (the tool indexed a moving branch, not a commit SHA).
- The line numbers drifted or point to a blank line or an unrelated method.
- The answer claims `A` calls `B`, when `B` is actually a similarly named helper in another module.
- Worse, when you ask about a feature that does not exist in the repository at all (e.g., Flask's "built-in gRPC server"), the tool happily cites a tangentially related test file and invents an explanation.

Most code-chat tools treat the repository as an undifferentiated pile of text chunks and ask an LLM to play parser, call-graph engine, and narrator all at once. Plumbline started from a simpler thesis: **codebase answers should be mechanically verifiable, pinned to an exact commit SHA, and honest about what static analysis can and cannot prove.**

---

## 2. Design: Deterministic Core, Model at the Edge, Verifier in the Middle

Plumbline separates **deterministic analysis** from **model-driven synthesis** with a hard boundary:

1. **Deterministic Core (Zero LLM, Zero Code Execution):**
   - Every repository is fetched as untrusted data via hardened shallow `git` (`core.hooksPath=`, `core.symlinks=false`, `core.fsmonitor=false`, `GIT_ALLOW_PROTOCOL=https`) and pinned to a 40-hex commit SHA *before* checkout (ADR-0005, ADR-0006).
   - Tree-sitter parses Python, TypeScript, and JavaScript statically into symbols, imports, exports, and calls. A deterministic `CallResolver` links calls using local scope, import maps, module attributes, re-exports, `self`/`this`/`super`, and inheritance — downgrading ambiguous dynamic calls to heuristic `REFERENCES` rather than fabricating `CALLS` (ADR-0002).
   - Architecture health (cycles, coupling/instability, SDP flags), 5-tier change-impact analysis, and architectural revision diffs (`GET /api/diff`) run 100% deterministically in SQLite + NetworkX with zero LLM calls.

2. **Model at the Edge (Bounded Investigator):**
   - When a user asks a natural-language question, `InvestigatorAgent` gets exactly 5 read-only tools (`search_symbol`, `get_callers`, `get_callees`, `read_span`, `expand_graph`) wrapped in `<untrusted_repo_data>` tags, with hard call (`8`) and token (`12,000`) budgets.
   - Instead of free-form prose, the model must emit structured JSON claims (`fact`, `inference`, `not_found`) with pinned 1-based inclusive citations, named identifiers, and optional edge claims.

3. **Verifier in the Middle (`ClaimVerifier`):**
   - Before any answer reaches the user, a deterministic, zero-LLM `ClaimVerifier` checks every citation's commit SHA, file existence, line bounds, named identifiers, structural graph edges, and secret hygiene (ADR-0004).
   - Claims are labeled `verified`, `partial`, `inference`, `unverified`, or `not_found`, and the UI collapses `unverified` claims by default so ungrounded statements never masquerade as proven facts.

---

## 3. Evaluation: The Ablation, What Surprised Us, and Where Simple Baselines Won

Rather than picking a retrieval stack by intuition, we ran a reproducible 6-configuration ablation (`A` through `F`) on `pallets/flask @ ab8149664182` (`eval/results/ablation_dev.md` for `N=8` dev questions; `eval/results/heldout/ablation_test.md` for `N=3` held-out test questions):

| Config | Dev File R@5 (`N=8`) | Dev File MRR (`N=8`) | Dev Index (ms) | Dev p50 (ms) | Test File MRR (`N=3`) |
| --- | ---: | ---: | ---: | ---: | ---: |
| A. Naive (40-line, MiniLM) | `0.8750` | `0.6146` | `795` | `9.75` | `0.6667` |
| B. Lexical (identifier BM25) | `0.8750` | `0.6823` | `1,776` | `6.22` | `0.8333` |
| C. Vector (`bge-small`) | `1.0000` | `0.7750` | `1,132` | `22.47` | `0.6667` |
| D. Hybrid (RRF) | `0.8750` | `0.8750` | `1,809` | `41.82` | `1.0000` |
| **E. Hybrid + Graph (`bge-small`)** | **`0.8750`** | **`0.8750`** | **`2,957`** | **`47.62`** | **`1.0000`** |
| F. E + Code Embed (`unixcoder-base`) | `0.8750` | `0.8125` | `357,657` | `57.29` | `1.0000` |

**What surprised us:**
- **The code-specific embedding model (`unixcoder-base`, Config F) was strictly worse for our constraints:** it took **357.7 seconds** to index Flask on CPU (120× slower than `bge-small` at 2.96s) and scored *lower* on Dev File MRR (`0.8125` vs. `0.8750`).
- **Simple identifier-aware BM25 (Config B) was remarkably strong:** `6.22 ms` p50 latency, `1.0000` Dev File R@10, and `0.8333` Test File MRR with zero GPU or vector overhead. That made it an easy choice for our lightweight Docker / CLI / MCP path when heavy vector dependencies are omitted.
- **Hybrid RRF (Configs D/E) delivered the best ranking precision:** jumping Dev File MRR from `0.6146` (Naive) to `0.8750`, and Held-out Test File MRR from `0.6667` to `1.0000` (ADR-0003).

On call resolution (`eval/results/resolution.json`, `eval/results/ts_resolution.json`), deterministic resolution reached **0.9500 P / 0.9500 R** on Python (`N=42` sites) and **1.0000 P / 1.0000 R** on TypeScript/JS (`N=13` sites).

---

## 4. Failures: Three Honest Failure Cases and What They Taught Us

Full details of all 6 documented failures live in `docs/failure-gallery.md`. Three stand out:

1. **Inherited method miss (`flask-dev-01`, `eval/results/hybrid_graph.json`):** Asking about `Flask.add_url_rule` missed `src/flask/sansio/app.py` (`File R@10 = 0.0`) because `Flask` inherits `add_url_rule` from `sansio.app.App`. *Lesson:* Graph expansion needs to traverse `EXTENDS` edges upward when a query names `Subclass.method`.
2. **Syntactically verified citation on an unanswerable question (`flask-test-05`, `eval/results/answers.json`):** Asking about Flask's nonexistent "gRPC server" split `gRPC` into single-letter token `g`, matching `tests/test_basic.py` (`test_g_iteration_protocol`). The offline mock baseline cited that real test span, and `ClaimVerifier` rightly marked the citation `verified` (the lines exist!) even though the answer failed to abstain (`abstention_accuracy = 0.0` on mock). *Lesson:* `ClaimVerifier` proves *physical grounding*, not *semantic relevance* — and single-character camelCase split tokens should be filtered.
3. **Low structural recall vs. git commit history (`eval/results/impact.md`):** Across 39 Flask function-change commits (`204` co-changed files), `all_structural_union` hit `0.0490` Micro Recall while `historical_co_change` hit `0.3431`. *Lesson:* Static analysis has real blind spots (decorators, dynamic dispatch), and raw git commits are noisy (bundled tests, docs, changelogs). Keeping `Historical Co-Change` as a separate, visually distinct tier alongside an explicit static-analysis caveat is far more honest than merging them into a single "impact score."

---

## 5. What We Would Build Next

- **Live LLM answer-quality & human rubric evaluation:** Run `repopilot eval-answers --split test --provider gemini` on Flask and `ky` and complete human review in `eval/results/human_rubric_answers.md` to measure real abstention accuracy.
- **Inheritance-aware retrieval & `src/` layout normalization:** Fix Failures 1 and 2 from `docs/failure-gallery.md` so `Flask.add_url_rule` resolves to `sansio.app.App` and Python `src/` layouts emit clean importable symbol names.
- **Lightweight intra-procedural type tracking:** Resolve `var = MyClass(); var.method()` and 3-segment `mod.Class.method` calls without violating the zero-execution boundary.
- **Additional Tree-sitter languages:** Extend the parser and resolver registry to Go and Rust while keeping the same deterministic provenance contract.
