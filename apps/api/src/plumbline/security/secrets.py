"""Secret scanning, redaction and log filtering (spec section 11, prompt step 08).

Secrets must be redacted before chunking, embedding, model context, logs and UI.
Files that exist solely to hold secrets (.env, private keys, certificates) are skipped entirely
by the scanner before their bytes are ever read.
"""

from __future__ import annotations

import logging
import math
import re
import traceback
from collections import Counter
from dataclasses import dataclass

REDACTED = "[REDACTED]"

# ------------------------------------------------------------------ secret file detection

_SECRET_FILENAMES: frozenset[str] = frozenset(
    {
        ".env",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        ".netrc",
        ".npmrc",
        ".pypirc",
        "credentials.json",
    }
)

_ALLOWED_ENV_EXAMPLES: frozenset[str] = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
        ".env.dist",
    }
)

_SECRET_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".keystore",
        ".ppk",
        ".crt",
        ".cer",
        ".der",
        ".p7b",
        ".p7c",
    }
)


def is_secret_file(rel_path: str) -> bool:
    """Return True if ``rel_path`` is a .env, private key, or certificate file to skip entirely."""
    name = rel_path.rsplit("/", 1)[-1].lower()
    if name in _ALLOWED_ENV_EXAMPLES:
        return False
    if name in _SECRET_FILENAMES:
        return True
    if name.startswith(".env."):
        return True
    dot = name.rfind(".")
    return dot > 0 and name[dot:] in _SECRET_EXTENSIONS


# ------------------------------------------------------------------------ entropy helpers

_HEX_RE = re.compile(r"^(?:0x)?[0-9a-fA-F]{16,}$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "example",
    "placeholder",
    "changeme",
    "replace_me",
    "your_",
    "dummy",
    "sample",
    "test_only",
    "fake_",
)


def shannon_entropy(value: str) -> float:
    """Compute Shannon entropy in bits per character."""
    if not value:
        return 0.0
    length = len(value)
    counts = Counter(value)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def _is_known_non_secret(token: str) -> bool:
    if _UUID_RE.fullmatch(token):
        return True
    if _HEX_RE.fullmatch(token):
        return True
    lower = token.lower()
    if any(marker in lower for marker in _PLACEHOLDER_MARKERS):
        return True
    return len(set(lower)) <= 4


def _has_mixed_char_classes(token: str) -> bool:
    classes = sum(
        [
            any(c.islower() for c in token),
            any(c.isupper() for c in token),
            any(c.isdigit() for c in token),
        ]
    )
    return classes >= 3


# ------------------------------------------------------------------------- regex patterns

_REGEX_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private_key_block",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
    ),
    (
        "github_token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})\b"),
    ),
    (
        "aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    (
        "openai_or_stripe_key",
        re.compile(r"\b(?:sk-(?:proj-|live-)?[A-Za-z0-9_-]{20,}|[sr]k_live_[A-Za-z0-9]{20,})\b"),
    ),
    (
        "google_api_key",
        re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
    ),
    (
        "slack_token",
        re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ),
    (
        "bearer_token",
        re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{20,})"),
    ),
    (
        "url_credentials",
        re.compile(r"https?://([^\s:/@]+:[^\s/@]+)@"),
    ),
)

# Contextual assignment: api_key = "...", SECRET_TOKEN: '...'
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b[A-Za-z0-9_]*(?:secret|token|api[_-]?key|password|passwd|private[_-]?key|access[_-]?key|auth[_-]?key)[A-Za-z0-9_]*"
    r"""\s*[:=]\s*['"]?([A-Za-z0-9_/+=-]{16,})['"]?"""
)

# Standalone high-entropy candidate token (no slashes, spaces, or quotes).
_HIGH_ENTROPY_TOKEN_RE = re.compile(r"\b([A-Za-z0-9_/+=-]{24,})\b")

_ASSIGNMENT_ENTROPY_MIN = 3.5
_STANDALONE_ENTROPY_MIN = 4.3


@dataclass(frozen=True, slots=True)
class SecretFinding:
    rule: str
    start: int
    end: int


def _merge_findings(findings: list[SecretFinding]) -> tuple[SecretFinding, ...]:
    if not findings:
        return ()
    ordered = sorted(findings, key=lambda f: (f.start, -(f.end - f.start)))
    merged: list[SecretFinding] = [ordered[0]]
    for current in ordered[1:]:
        prev = merged[-1]
        if current.start < prev.end:
            if current.end > prev.end:
                merged[-1] = SecretFinding(rule=prev.rule, start=prev.start, end=current.end)
        else:
            merged.append(current)
    return tuple(merged)


def find_secrets(text: str) -> tuple[SecretFinding, ...]:
    """Detect secrets in ``text`` using regex rules plus Shannon entropy checks."""
    if not text:
        return ()

    findings: list[SecretFinding] = []

    for rule_name, pattern in _REGEX_RULES:
        for match in pattern.finditer(text):
            group = 1 if match.lastindex else 0
            findings.append(
                SecretFinding(rule=rule_name, start=match.start(group), end=match.end(group))
            )

    for match in _ASSIGNMENT_RE.finditer(text):
        value = match.group(1)
        if not _is_known_non_secret(value) and shannon_entropy(value) >= _ASSIGNMENT_ENTROPY_MIN:
            findings.append(
                SecretFinding(
                    rule="high_entropy_assignment", start=match.start(1), end=match.end(1)
                )
            )

    for match in _HIGH_ENTROPY_TOKEN_RE.finditer(text):
        token = match.group(1)
        if (
            not _is_known_non_secret(token)
            and _has_mixed_char_classes(token)
            and shannon_entropy(token) >= _STANDALONE_ENTROPY_MIN
        ):
            findings.append(
                SecretFinding(rule="high_entropy_token", start=match.start(1), end=match.end(1))
            )

    return _merge_findings(findings)


def redact(text: str) -> str:
    """Replace every detected secret in ``text`` with ``[REDACTED]``."""
    findings = find_secrets(text)
    if not findings:
        return text
    parts: list[str] = []
    cursor = 0
    for finding in findings:
        parts.append(text[cursor : finding.start])
        parts.append(REDACTED)
        cursor = finding.end
    parts.append(text[cursor:])
    return "".join(parts)


# ------------------------------------------------------------------------- logging filter


class SecretRedactingFilter(logging.Filter):
    """Logging filter that redacts secrets from messages and formatted tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
        except Exception:
            formatted = str(record.msg)
        redacted = redact(formatted)
        if redacted != formatted:
            record.msg = redacted
            record.args = None

        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        elif record.exc_info and record.exc_info[0] is not None:
            tb_text = "".join(traceback.format_exception(*record.exc_info))
            redacted_tb = redact(tb_text)
            if redacted_tb != tb_text:
                record.exc_text = redacted_tb
                record.exc_info = None
        return True


def install_secret_log_filter(logger_name: str | None = None) -> SecretRedactingFilter:
    """Attach a ``SecretRedactingFilter`` to the given logger (default: root) and its handlers."""
    target = logging.getLogger(logger_name)
    existing = next((f for f in target.filters if isinstance(f, SecretRedactingFilter)), None)
    log_filter = existing or SecretRedactingFilter()
    if existing is None:
        target.addFilter(log_filter)
    for handler in target.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
            handler.addFilter(log_filter)
    return log_filter
