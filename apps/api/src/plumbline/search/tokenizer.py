"""Identifier-aware tokenizer for code search (spec section 6, step 22).

Splits ``camelCase``, ``PascalCase``, acronyms (``HTTPResponse`` -> ``http``, ``response``),
and ``snake_case`` identifiers into component tokens while ALWAYS retaining the original
lowercased token so exact identifier queries match with maximum specificity.
"""

from __future__ import annotations

import re

_RAW_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_ALPHA_DIGIT_RE = re.compile(r"(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])")


def tokenize_identifier(identifier: str) -> list[str]:
    """Tokenize a single code identifier, preserving the original token plus split sub-tokens.

    Examples:
        - ``"getUserById"`` -> ``["getuserbyid", "get", "user", "by", "id"]``
        - ``"parse_http_header"`` -> ``["parse_http_header", "parse", "http", "header"]``
        - ``"HTTPResponseParser"`` -> ``["httpresponseparser", "http", "response", "parser"]``
    """
    cleaned = identifier.strip()
    if not cleaned:
        return []

    original_lower = cleaned.lower()
    tokens: list[str] = [original_lower]
    seen: set[str] = {original_lower}

    # Split on underscores first (snake_case), then camelCase/acronym boundaries, then alpha/digit.
    for underscore_part in cleaned.split("_"):
        if not underscore_part:
            continue
        u_lower = underscore_part.lower()
        if u_lower not in seen:
            seen.add(u_lower)
            tokens.append(u_lower)

        for camel_part in _CAMEL_BOUNDARY_RE.split(underscore_part):
            if not camel_part:
                continue
            c_lower = camel_part.lower()
            if c_lower not in seen:
                seen.add(c_lower)
                tokens.append(c_lower)

            for sub in _ALPHA_DIGIT_RE.split(camel_part):
                s_lower = sub.lower()
                if s_lower and s_lower not in seen:
                    seen.add(s_lower)
                    tokens.append(s_lower)

    return tokens


def tokenize_text(text: str) -> list[str]:
    """Tokenize arbitrary code or query text using the identifier-aware tokenizer."""
    out: list[str] = []
    for match in _RAW_TOKEN_RE.finditer(text):
        out.extend(tokenize_identifier(match.group(0)))
    return out


def tokenize_for_fts(text: str) -> str:
    """Return a whitespace-delimited token string suitable for SQLite FTS5 indexing."""
    return " ".join(tokenize_text(text))


def build_fts_query(query: str) -> str:
    """Convert a raw user/identifier query into a safe SQLite FTS5 MATCH expression.

    Preserves original compound identifiers and joins distinct query tokens with ``OR``
    (exact matches score higher in BM25 because they match more terms and weighted columns).
    Returns an empty string if the query has no searchable tokens.
    """
    tokens = tokenize_text(query)
    if not tokens:
        return ""
    deduped: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if tok not in seen:
            seen.add(tok)
            deduped.append(tok)
    # Quote every token so FTS5 reserved keywords (AND, OR, NOT, NEAR) are treated as literals.
    return " OR ".join(f'"{tok}"' for tok in deduped)
