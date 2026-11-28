"""Optional GitHub Action PR blast-radius and architectural diff comment generator (step 48)."""

from plumbline.action.pr_comment import (
    PR_COMMENT_MARKER,
    FileImpactSummary,
    PRBlastRadiusReport,
    analyze_pr_blast_radius,
    render_pr_comment_markdown,
)

__all__ = [
    "PR_COMMENT_MARKER",
    "FileImpactSummary",
    "PRBlastRadiusReport",
    "analyze_pr_blast_radius",
    "render_pr_comment_markdown",
]
