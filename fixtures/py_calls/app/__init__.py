"""Package entry point with direct and aliased re-exports."""

from .utils import compute_tax as tax
from .utils import format_banner

__all__ = ["format_banner", "tax"]
