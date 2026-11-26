# History-Based Impact Validation (flask @ `ab8149664182`)

- **Commits scanned:** 200
- **Function-change commits evaluated:** 39
- **Max traversal depth:** 2
- **Co-change training commits:** 500 (`chronological_holdout_no_leakage`)

> **Caveat:** Commits in git history frequently include unrelated edits (tests, documentation, changelog entries, or bundled refactors). Precision and recall against commit co-changes are therefore a noisy, approximate proxy rather than hand-labelled ground truth.

| Tier | Commits w/ Preds | TP | Pred | GT | Micro P | Micro R | Macro P | Macro R |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `direct_reference` | 5/39 | 1 | 10 | 204 | 0.1000 | 0.0049 | 0.2000 | 0.0085 |
| `import_dependency` | 13/39 | 0 | 26 | 204 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| `type_relation` | 0/39 | 0 | 0 | 204 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| `heuristic_reference` | 19/39 | 9 | 56 | 204 | 0.1607 | 0.0441 | 0.2588 | 0.0692 |
| `historical_co_change` | 36/39 | 70 | 498 | 204 | 0.1406 | 0.3431 | 0.1725 | 0.3809 |
| `all_structural_union` (summary only) | 27/39 | 10 | 85 | 204 | 0.1176 | 0.0490 | 0.1636 | 0.0778 |

## Limitations

- Commits in git history frequently include unrelated edits (tests, documentation, changelog entries, or bundled refactors). Precision and recall against commit co-changes are therefore a noisy, approximate proxy rather than hand-labelled ground truth.
- Function-line matching maps historical diff hunks onto symbols at the pinned HEAD commit (ab8149664182), so older commits where line numbers shifted significantly may miss or mis-map the modified function.
- Dynamic dispatch, string-based decorators, and runtime plugin registrations are not visible to static AST/call resolution.
- Co-change edges were trained on 500 strictly older commits (chronological_holdout_no_leakage) to prevent temporal leakage from the evaluated commits.
