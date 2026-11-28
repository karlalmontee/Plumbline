# Optional GitHub Action: PR Blast Radius & Architectural Diff

Plumbline ships an **optional, deterministic, zero-LLM** composite GitHub Action at `.github/actions/plumbline-pr-blast-radius/action.yml` that indexes the `base` and `head` commits of a pull request (using `git archive`, never executing PR code) and generates a PR comment summarizing:

- Added/removed modules and structural edge deltas by edge type
- Newly introduced or resolved import cycles
- Top module coupling/instability shifts
- 5-tier change-impact blast radius (`direct_reference`, `import_dependency`, `type_relation`, `heuristic_reference`, `historical_co_change`) with the static-analysis completeness caveat

## Local Dry-Run (No Posting, No Network)

You can preview the exact PR comment locally between any two directories or checkouts:

```bash
repopilot pr-comment \
  --base-dir /path/to/base-checkout \
  --head-dir /path/to/head-checkout \
  --depth 2 \
  --dry-run
```

Options:
- `--base-sha <40-hex>` / `--head-sha <40-hex>`: Optional explicit commit SHAs.
- `--changed-files <csv>`: Optional comma-separated list of changed relative file paths (auto-detected via content hash diff if omitted).
- `--depth <1..6>`: Impact traversal depth (default `2`).
- `--dry-run`: Print the rendered Markdown comment to stdout without posting (default `true`).
- `--output <path>`: Also write the rendered Markdown comment to a file.
- `--json`: Emit structured JSON instead of Markdown.

## Enabling the Optional GitHub Workflow

Because this action is optional, it is **not** enabled by default in `.github/workflows/`. To enable it on pull requests, copy the workflow below into `.github/workflows/plumbline-pr-blast-radius.yml`:

```yaml
name: Plumbline PR Blast Radius

on:
  pull_request:
    types: [opened, synchronize, reopened]

permissions:
  contents: read
  pull-requests: write

jobs:
  blast-radius:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository history
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Run Plumbline PR Blast Radius
        uses: ./.github/actions/plumbline-pr-blast-radius
        with:
          base-sha: ${{ github.event.pull_request.base.sha }}
          head-sha: ${{ github.event.pull_request.head.sha }}
          depth: "2"
          # Set dry-run to "false" to post/update the PR comment.
          dry-run: "true"
          github-token: ${{ secrets.GITHUB_TOKEN }}
```

## Safety Notes

- The action uses `git -c core.hooksPath= archive` to export base and head snapshots into temporary directories and only parses source files with Tree-sitter; it never imports or executes code from the pull request.
- Keep `dry-run: "true"` for read-only log previews or fork PRs where `pull-requests: write` is unavailable.
- Comments include the HTML marker `<!-- plumbline-pr-blast-radius -->` so subsequent pushes update the existing comment instead of creating duplicates.
