# Answer-Quality Evaluation (flask @ `ab8149664182`, `test` split)

- **Provider mode:** MOCK OFFLINE BASELINE (not a real LLM; re-run with `--provider gemini` and `GEMINI_API_KEY` for live LLM measurements)
- **Model:** `mock-investigator-v1`
- **Sample size:** 5 questions (3 answerable, 2 unanswerable)
- **Human review status:** `not_reviewed` (rubric sample size: 5)

| Metric | Value | Counts |
| :--- | ---: | :--- |
| Citation precision | 1.0000 | 5 / 5 valid citations |
| Verified-claim rate | 1.0000 | 5 / 5 non-abstention claims |
| Unsupported-claim rate | 0.0000 | 0 / 5 (unverified=0, partial=0) |
| Abstention accuracy (unanswerable) | 0.0000 | 0 / 2 abstained |
| False abstention rate (answerable) | 0.0000 | 0 / 3 abstained |

| Question ID | Answerable | Status | Abstained | Citations (valid/total) | Verified Claims | Expected File Hit |
| :--- | :---: | :--- | :---: | ---: | ---: | :---: |
| `flask-test-01` | yes | `completed` | no | 1/1 | 1/1 | no |
| `flask-test-02` | yes | `completed` | no | 1/1 | 1/1 | yes |
| `flask-test-03` | yes | `completed` | no | 1/1 | 1/1 | no |
| `flask-test-04` | no | `completed` | no | 1/1 | 1/1 | - |
| `flask-test-05` | no | `completed` | no | 1/1 | 1/1 | - |
