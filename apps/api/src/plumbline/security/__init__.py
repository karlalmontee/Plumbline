"""Security guardrails for untrusted input (spec section 11)."""

from plumbline.security.secrets import (
    REDACTED,
    SecretFinding,
    SecretRedactingFilter,
    find_secrets,
    install_secret_log_filter,
    is_secret_file,
    redact,
    shannon_entropy,
)
from plumbline.security.url_validator import (
    CanonicalRepoURL,
    URLRejectReason,
    URLValidationError,
    allowed_hosts_from_env,
    ensure_public_resolution,
    validate_repo_url,
)

__all__ = [
    "REDACTED",
    "CanonicalRepoURL",
    "SecretFinding",
    "SecretRedactingFilter",
    "URLRejectReason",
    "URLValidationError",
    "allowed_hosts_from_env",
    "ensure_public_resolution",
    "find_secrets",
    "install_secret_log_filter",
    "is_secret_file",
    "redact",
    "shannon_entropy",
    "validate_repo_url",
]
