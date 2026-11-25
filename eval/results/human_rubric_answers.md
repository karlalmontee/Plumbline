# Human Answer-Quality Rubric Sheet (flask @ `ab8149664182`)

- **Review status:** `NOT YET HUMAN-REVIEWED` (`not_reviewed`)
- **Sample size:** 5 of 5 `test`-split questions
- **Provider / model:** `mock` (`mock-investigator-v1`, mode=`mock`)
- **Source artifact:** `eval/results/answers.json`

## Scoring Rubric

- **Correctness (0-2):** 0 = factually wrong or hallucinated, 1 = partially accurate, 2 = accurate against the pinned commit.
- **Completeness (0-2):** 0 = misses the core mechanism, 1 = identifies entry symbol only, 2 = explains the full mechanism asked.
- **Citation Grounding (0-2):** 0 = invalid/irrelevant citations, 1 = valid file but coarse span, 2 = exact lines directly support the claim.
- **Abstention Appropriateness (`Pass`/`Fail`/`N/A`):** For unanswerable questions, `Pass` if the system abstained cleanly without inventing symbols.

## Scoreboard (To Be Filled by Human Reviewer)

| Question ID | Answerable | Correctness (0-2) | Completeness (0-2) | Citation Grounding (0-2) | Abstention | Reviewer Notes |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `flask-test-01` | yes | _TBD_ | _TBD_ | _TBD_ | _TBD_ | _not yet reviewed_ |
| `flask-test-02` | yes | _TBD_ | _TBD_ | _TBD_ | _TBD_ | _not yet reviewed_ |
| `flask-test-03` | yes | _TBD_ | _TBD_ | _TBD_ | _TBD_ | _not yet reviewed_ |
| `flask-test-04` | no | _TBD_ | _TBD_ | _TBD_ | _TBD_ | _not yet reviewed_ |
| `flask-test-05` | no | _TBD_ | _TBD_ | _TBD_ | _TBD_ | _not yet reviewed_ |

## Sampled Answers for Review

### 1. `flask-test-01` (answerable)

- **Question:** How does Flask.url_for build an external or relative URL for an endpoint?
- **Status:** `completed` (abstained=`False`, tool_calls=2)
- **Answer summary:** src.flask.helpers.url_for is defined in src/flask/helpers.py (lines 188-239) in commit ab8149664182.
- **Verified claims:**
  - `[verified]` (fact) src.flask.helpers.url_for is located in src/flask/helpers.py at lines 188-239. — citations: `src/flask/helpers.py:188-239` (valid)

### 2. `flask-test-02` (answerable)

- **Question:** How does Flask.handle_user_exception find and invoke a registered error handler?
- **Status:** `completed` (abstained=`False`, tool_calls=2)
- **Answer summary:** src.flask.app.Flask.handle_user_exception is defined in src/flask/app.py (lines 779-809) in commit ab8149664182.
- **Verified claims:**
  - `[verified]` (fact) src.flask.app.Flask.handle_user_exception is located in src/flask/app.py at lines 779-809. — citations: `src/flask/app.py:779-809` (valid)

### 3. `flask-test-03` (answerable)

- **Question:** How does Flask.make_response convert a view return value into a Response object?
- **Status:** `completed` (abstained=`False`, tool_calls=2)
- **Answer summary:** src.flask.helpers.make_response is defined in src/flask/helpers.py (lines 139-185) in commit ab8149664182.
- **Verified claims:**
  - `[verified]` (fact) src.flask.helpers.make_response is located in src/flask/helpers.py at lines 139-185. — citations: `src/flask/helpers.py:139-185` (valid)

### 4. `flask-test-04` (unanswerable)

- **Question:** Where in Flask is the built-in WebSocket frame parser and pub/sub broker implemented?
- **Status:** `completed` (abstained=`False`, tool_calls=2)
- **Answer summary:** docs/web-security.rst is defined in docs/web-security.rst (lines 161-200) in commit ab8149664182.
- **Verified claims:**
  - `[verified]` (fact) docs/web-security.rst is located in docs/web-security.rst at lines 161-200. — citations: `docs/web-security.rst:161-200` (valid)

### 5. `flask-test-05` (unanswerable)

- **Question:** How does Flask's internal gRPC server register protobuf service descriptors?
- **Status:** `completed` (abstained=`False`, tool_calls=2)
- **Answer summary:** tests.test_basic.test_g_iteration_protocol is defined in tests/test_basic.py (lines 1739-1744) in commit ab8149664182.
- **Verified claims:**
  - `[verified]` (fact) tests.test_basic.test_g_iteration_protocol is located in tests/test_basic.py at lines 1739-1744. — citations: `tests/test_basic.py:1739-1744` (valid)
