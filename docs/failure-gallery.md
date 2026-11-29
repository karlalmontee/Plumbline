# Plumbline Failure Gallery

Real, measured failure cases observed during Plumbline's evaluation runs — with the exact retrieved context, root cause, and possible fix. Every case below is backed by a checked-in result file under `eval/results/`.

---

## Failure 1: Inherited Method Retrieval Miss on `Flask.add_url_rule`

- **Source:** `eval/results/hybrid_graph.json` (`flask-dev-01`, `pallets/flask @ ab8149664182`, `dev` split)
- **Question:** *"How does `Flask.add_url_rule` register a URL rule and attach a view function?"*
- **Expected file:** `src/flask/sansio/app.py` (`flask.sansio.app.App.add_url_rule`)
- **Observed outcome:** `file_recall_at_5 = 0.0`, `file_recall_at_10 = 0.0`, `first_relevant_rank = null`.
- **Retrieved context:** Top-ranked chunks came from `src/flask/app.py` (which subclasses `sansio.app.App` and mentions `Flask` + `add_url_rule` in docstrings/delegates) and test modules referencing `app.add_url_rule(...)`, pushing the actual base implementation in `src/flask/sansio/app.py` outside the top 10.
- **Root cause:** The query names the subclass (`Flask.add_url_rule`), while the defining method lives on the parent class (`App.add_url_rule`) in `src/flask/sansio/app.py`. Graph expansion expanded callers/callees from initial lexical hits rather than following `EXTENDS` upward from `Flask` to `App` when a method name is queried on a subclass.
- **Possible fix:** During graph expansion, when a query matches `Class.method` and `Class` has an `EXTENDS` edge to `Base` that defines `method`, explicitly boost `Base.method` into the candidate pool.

---

## Failure 2: `src/` Layout Prefix Mismatch Drops Python Symbol Metrics to `0.0000`

- **Source:** `eval/results/hybrid_graph.json` & `eval/results/per_language.md` (`pallets/flask @ ab8149664182`, `dev` split, `N=8` answerable questions)
- **Observed outcome:** `File R@5 = 0.8750`, `File MRR = 0.8750`, yet `Symbol R@5 = 0.0000`, `Symbol MRR = 0.0000`.
- **Retrieved context:** Indexed symbols in Flask's `src/` layout are stored as `src.flask.app.Flask.full_dispatch_request` and `src.flask.sansio.blueprints.Blueprint.register`, whereas `eval/benchmarks/flask_questions.yaml` labels symbols by importable Python module path (`flask.app.Flask.full_dispatch_request`).
- **Root cause:** The Python module-name derivation converts relative file paths directly to dotted names without stripping a leading `src/` source root (unlike `pyproject.toml` package discovery).
- **Possible fix:** Detect `src/` layout (e.g. `src/<pkg>/__init__.py` or `pyproject.toml` `packages` config) during module-name normalization so `src/flask/app.py` maps to `flask.app`, or normalize leading `src.` in symbol matching.

---

## Failure 3: Top-Level Helper Wrapper Ranked Above Class Method (`url_for` & `make_response`)

- **Source:** `eval/results/answers.json` (`flask-test-01` and `flask-test-03`, `pallets/flask @ ab8149664182`, `test` split)
- **Questions:**
  - `flask-test-01`: *"How does `Flask.url_for` build an external or relative URL for an endpoint?"*
  - `flask-test-03`: *"How does `Flask.make_response` convert a view return value into a Response object?"*
- **Retrieved context:**
  - `flask-test-01`: `search_symbol('url_for') -> 3 hits`; agent read `src/flask/helpers.py:188-239` (`src.flask.helpers.url_for`) instead of `Flask.url_for` in `src/flask/app.py` -> `expected_file_hit: false`.
  - `flask-test-03`: `search_symbol('make_response') -> 9 hits`; agent read `src/flask/helpers.py:139-185` (`src.flask.helpers.make_response`) instead of `Flask.make_response` in `src/flask/app.py` -> `expected_file_hit: false`.
- **Root cause:** The query extractor stripped the `Flask.` class qualifier and searched only the bare method name (`url_for`, `make_response`). Shorter top-level helper functions in `helpers.py` scored higher in BM25 than the longer method on `Flask` in `app.py`.
- **Possible fix:** Preserve dotted `Class.method` qualifiers in lexical queries and add a ranking bonus when both the enclosing class name and method name match the query.

---

## Failure 4: Syntactically Verified Citation on an Unanswerable Question (`gRPC` & `WebSocket`)

- **Source:** `eval/results/answers.json` (`flask-test-04` and `flask-test-05`, `pallets/flask @ ab8149664182`, `test` split, `mock-investigator-v1` offline baseline)
- **Questions:**
  - `flask-test-04` (unanswerable): *"Where in Flask is the built-in WebSocket frame parser and pub/sub broker implemented?"*
  - `flask-test-05` (unanswerable): *"How does Flask's internal gRPC server register protobuf service descriptors?"*
- **Retrieved context:**
  - `flask-test-04`: `search_symbol('WebSocket') -> 7 hits`, top hit `docs/web-security.rst:161-200`.
  - `flask-test-05`: `search_symbol('gRPC') -> 10 hits`, top hit `tests/test_basic.py:1739-1744` (`test_g_iteration_protocol` matched via camelCase splitting of `gRPC` -> `g` + `RPC`).
- **Observed outcome:** `abstention_accuracy = 0.0000` (`0/2` abstained). Both answers produced `verified` citations (`valid: true`) because the cited files, line ranges, and identifiers genuinely exist at commit `ab8149664182` — even though they do not answer the question.
- **Root cause:** Two compounding causes: (1) identifier-aware tokenization splits `gRPC` into single-character token `g`, which matches Flask's `flask.g` tests; (2) the deterministic offline mock provider always cites the top search hit rather than judging semantic relevance, and `ClaimVerifier` intentionally verifies *physical existence*, not *semantic relevance* (ADR-0004).
- **Possible fix:** Drop 1-character tokens (`len < 2`) from camelCase splits unless exact-matched, enforce a minimum relevance score threshold before returning hits, and run live LLM evaluation (`--provider gemini`) with explicit abstention prompts to measure real model abstention accuracy.

---

## Failure 5: Call Resolver Downgrade on Chained `module.Class.method` and Untyped Instance Calls

- **Source:** `eval/results/resolution.json` (`cs19` and `cs30`, `fixtures/py_resolution_bench`, `N=42` sites; overall Precision `0.9500`, Recall `0.9500`)
- **Sites:**
  - `cs19` (`shop/reporting.py:27`): `pricing_mod.PriceTag.label` — expected `CALLS` (`module_attr`), predicted `REFERENCES` (`textual`).
  - `cs30` (`shop/workflow.py:48`): `svc.compute_fee` where `svc = CheckoutService(...)` — expected `CALLS` (`self_method`), predicted `REFERENCES` (`textual`).
- **Root cause:** `CallResolver` resolves 2-segment `module_alias.symbol` calls and `self`/`cls`/`super()` method calls, but does not yet resolve 3-segment `module_alias.Class.method` chains (`cs19`) or track local variable constructor assignments (`svc = CheckoutService()`) within a function body (`cs30`). Because the target name is unique, the resolver conservatively downgrades both to heuristic `REFERENCES` (`textual`) rather than guessing `CALLS`.
- **Possible fix:** Extend `module_attr` resolution to walk `alias -> module -> Class -> method` for 3+ segments, and add lightweight intra-procedural assignment tracking (`var = KnownClass(...)`) inside each function scope.

---

## Failure 6: Low Structural Impact Recall Against Git History Co-Change Proxy

- **Source:** `eval/results/impact.json` & `eval/results/impact.md` (`pallets/flask @ ab8149664182`, `200` commits scanned, `39` function-change commits evaluated, `500` older co-change training commits, depth `2`)
- **Observed outcome:**
  - `direct_reference`: Micro Precision `0.1000`, Micro Recall `0.0049` (`1` TP / `10` Pred / `204` GT).
  - `all_structural_union`: Micro Precision `0.1176`, Micro Recall `0.0490` (`10` TP / `85` Pred / `204` GT).
  - `historical_co_change`: Micro Precision `0.1406`, Micro Recall `0.3431` (`70` TP / `498` Pred / `204` GT).
- **Root cause:** Two factors: (1) static call resolution misses dynamic dispatch, decorator-registered hooks, and runtime plugin wiring; (2) git commits bundle tests, documentation, changelogs, and unrelated refactors alongside function edits, making raw commit co-change a noisy proxy that over-penalizes structural precision and recall.
- **Possible fix:** Filter non-source files (`docs/`, `CHANGES.rst`, lockfiles) out of the historical evaluation denominator as a separate "source-only" metric alongside the unfiltered metric, and keep `Historical Co-Change` visually distinct as a separate tier from structural impact (already enforced in API, CLI, MCP, and Web UI).
