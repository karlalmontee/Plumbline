"""Repository URL validation and SSRF protection (spec section 11, prompt step 05).

Every repository URL is hostile input. ``validate_repo_url`` accepts exactly one shape::

    https://<allowed-host>/<owner>/<repo>[.git][/]

and returns the canonical form ``https://<host>/<owner>/<repo>`` (lower-cased, no ``.git``, no
trailing slash). Anything else is rejected with a machine-readable reason. The checks are
deliberately strict: it is cheaper to ask a user to paste a cleaner URL than to reason about what
a lenient parser might let through.

Layered defences:

1. **Syntax** - ASCII only, no whitespace, control characters, backslashes or percent-encoding
   (which defeats encoded-dot and encoded-separator tricks).
2. **Scheme** - ``https`` only.
3. **Authority** - no userinfo (``user@host``), no port (not even ``:443``), no IP literals in any
   notation (dotted, integer, hex, octal, short-form, IPv6), no trailing-dot hosts.
4. **Allowlist** - the host must exactly equal an entry in ``ALLOWED_HOSTS`` (default
   ``github.com``). Subdomains and lookalikes are not matched.
5. **Path** - exactly ``/<owner>/<repo>``; no query, fragment, dot segments or extra segments.
6. **Resolution** (``ensure_public_resolution``) - before any network fetch, the host's resolved
   addresses must all be globally routable. This blocks DNS entries that point at loopback,
   private, link-local (cloud metadata), CGNAT or reserved ranges. The fetcher calls it in step 06.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

DEFAULT_ALLOWED_HOSTS: frozenset[str] = frozenset({"github.com"})
MAX_URL_LENGTH = 300

# GitHub owner: 1-39 chars, alphanumeric or single hyphens, no leading/trailing hyphen.
_OWNER_RE = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}$")
# GitHub repository name: 1-100 chars of letters, digits, '.', '_', '-'.
_REPO_RE = re.compile(r"^[a-z0-9._-]{1,100}$")
# Hostname: dot-separated DNS labels.
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
# Any host made only of digits, dots and hex markers could be parsed as an IPv4 address by some
# resolver (e.g. "127.1", "2130706433", "0x7f.0.0.1", "0177.0.0.1").
_NUMERIC_HOST_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*$")


class URLRejectReason(StrEnum):
    EMPTY = "empty"
    TOO_LONG = "too_long"
    INVALID_CHARACTERS = "invalid_characters"
    PERCENT_ENCODING = "percent_encoding"
    SCHEME = "scheme_not_https"
    USERINFO = "userinfo_not_allowed"
    PORT = "port_not_allowed"
    IP_LITERAL = "ip_literal_not_allowed"
    INVALID_HOST = "invalid_host"
    HOST_NOT_ALLOWED = "host_not_allowed"
    QUERY_OR_FRAGMENT = "query_or_fragment_not_allowed"
    INVALID_PATH = "invalid_path"
    INVALID_OWNER = "invalid_owner"
    INVALID_REPO = "invalid_repo"
    PRIVATE_ADDRESS = "resolves_to_non_public_address"
    UNRESOLVABLE = "unresolvable_host"


class URLValidationError(ValueError):
    """The URL was rejected. ``reason`` is stable and safe to show to clients."""

    def __init__(self, reason: URLRejectReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True, slots=True)
class CanonicalRepoURL:
    host: str
    owner: str
    repo: str

    @property
    def url(self) -> str:
        return f"https://{self.host}/{self.owner}/{self.repo}"

    @property
    def display_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    def __str__(self) -> str:
        return self.url


def allowed_hosts_from_env(env: Mapping[str, str] | None = None) -> frozenset[str]:
    """Parse ``ALLOWED_HOSTS`` (comma-separated). Unset or blank means the default allowlist."""
    source = os.environ if env is None else env
    raw = source.get("ALLOWED_HOSTS", "")
    hosts = frozenset(h.strip().lower() for h in raw.split(",") if h.strip())
    if not hosts:
        return DEFAULT_ALLOWED_HOSTS
    for host in hosts:
        if not _is_valid_hostname(host) or _looks_like_ip(host):
            raise ValueError(f"ALLOWED_HOSTS contains an invalid hostname: {host!r}")
    return hosts


def _reject(reason: URLRejectReason, message: str) -> URLValidationError:
    return URLValidationError(reason, message)


def _is_valid_hostname(host: str) -> bool:
    labels = host.split(".")
    return len(host) <= 253 and len(labels) >= 2 and all(_LABEL_RE.fullmatch(lb) for lb in labels)


def _looks_like_ip(host: str) -> bool:
    candidate = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return bool(_NUMERIC_HOST_RE.fullmatch(candidate)) or ":" in candidate
    return True


def validate_repo_url(url: str, allowed_hosts: Iterable[str] | None = None) -> CanonicalRepoURL:
    """Validate an untrusted repository URL and return its canonical form.

    Raises ``URLValidationError`` with a ``URLRejectReason`` on any violation. Performs no network
    access; call ``ensure_public_resolution`` before fetching.
    """
    hosts = (
        allowed_hosts_from_env()
        if allowed_hosts is None
        else frozenset(h.lower() for h in allowed_hosts)
    )

    candidate = url.strip()
    if not candidate:
        raise _reject(URLRejectReason.EMPTY, "URL is empty.")
    if len(candidate) > MAX_URL_LENGTH:
        raise _reject(URLRejectReason.TOO_LONG, f"URL is longer than {MAX_URL_LENGTH} characters.")
    if not candidate.isascii() or any(
        c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in candidate
    ):
        raise _reject(
            URLRejectReason.INVALID_CHARACTERS,
            "URL must be ASCII without whitespace or control characters.",
        )
    if "\\" in candidate:
        raise _reject(URLRejectReason.INVALID_CHARACTERS, "Backslashes are not allowed in URLs.")
    if "%" in candidate:
        raise _reject(URLRejectReason.PERCENT_ENCODING, "Percent-encoded URLs are not accepted.")

    scheme, sep, rest = candidate.partition("://")
    if not sep or scheme.lower() != "https":
        raise _reject(URLRejectReason.SCHEME, "Only https:// URLs are accepted.")

    parts = urlsplit("https://" + rest)
    netloc = parts.netloc
    if "@" in netloc:
        raise _reject(URLRejectReason.USERINFO, "Credentials or userinfo are not allowed in URLs.")

    host = netloc.lower()
    if host.startswith("["):
        raise _reject(URLRejectReason.IP_LITERAL, "IP address hosts are not allowed.")
    if ":" in host:
        raise _reject(URLRejectReason.PORT, "Explicit ports are not allowed.")
    if _looks_like_ip(host):
        raise _reject(URLRejectReason.IP_LITERAL, "IP address hosts are not allowed.")
    if not _is_valid_hostname(host):
        raise _reject(URLRejectReason.INVALID_HOST, "Host is not a valid DNS name.")
    if host not in hosts:
        raise _reject(
            URLRejectReason.HOST_NOT_ALLOWED,
            f"Host is not allowed. Allowed: {', '.join(sorted(hosts))}.",
        )

    if parts.query or parts.fragment or "?" in rest or "#" in rest:
        raise _reject(
            URLRejectReason.QUERY_OR_FRAGMENT, "Query strings and fragments are not allowed."
        )

    path = parts.path
    if path.endswith("/"):
        path = path[:-1]
    segments = path.split("/")[1:] if path.startswith("/") else []
    if len(segments) != 2 or any(s in ("", ".", "..") for s in segments):
        raise _reject(
            URLRejectReason.INVALID_PATH, "Expected exactly https://<host>/<owner>/<repo>."
        )

    owner, repo = (s.lower() for s in segments)
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    if not _OWNER_RE.fullmatch(owner):
        raise _reject(URLRejectReason.INVALID_OWNER, "Repository owner name is not valid.")
    if repo in ("", ".", "..") or not _REPO_RE.fullmatch(repo):
        raise _reject(URLRejectReason.INVALID_REPO, "Repository name is not valid.")

    return CanonicalRepoURL(host=host, owner=owner, repo=repo)


Resolver = Callable[[str], list[str]]


def _system_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop IPv6 zone id
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def ensure_public_resolution(host: str, resolve: Resolver | None = None) -> list[str]:
    """Resolve ``host`` and require every address to be globally routable.

    Returns the resolved addresses. Raises ``URLValidationError`` if resolution fails, returns
    nothing, or yields any loopback, private, link-local, CGNAT, multicast or reserved address.
    ``resolve`` is injectable so tests never touch the network.
    """
    resolver = resolve or _system_resolver
    try:
        addresses = resolver(host)
    except (OSError, UnicodeError) as exc:
        raise _reject(URLRejectReason.UNRESOLVABLE, "Host could not be resolved.") from exc
    if not addresses:
        raise _reject(URLRejectReason.UNRESOLVABLE, "Host resolved to no addresses.")
    for address in addresses:
        try:
            public = _is_public(address)
        except ValueError as exc:
            raise _reject(
                URLRejectReason.UNRESOLVABLE, "Resolver returned an invalid address."
            ) from exc
        if not public:
            raise _reject(URLRejectReason.PRIVATE_ADDRESS, "Host resolves to a non-public address.")
    return addresses
