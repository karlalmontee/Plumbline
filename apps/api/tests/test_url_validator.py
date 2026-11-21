"""Table-driven tests for the repository URL validator (prompt step 05).

Each hostile case names the attack it represents and the exact reason it must be rejected with.
"""

from __future__ import annotations

import pytest

from plumbline.security.url_validator import (
    DEFAULT_ALLOWED_HOSTS,
    CanonicalRepoURL,
    URLRejectReason,
    URLValidationError,
    allowed_hosts_from_env,
    ensure_public_resolution,
    validate_repo_url,
)

R = URLRejectReason
GITHUB = frozenset({"github.com"})

# ------------------------------------------------------------------------------- valid URLs

VALID: list[tuple[str, str]] = [
    ("https://github.com/pallets/flask", "https://github.com/pallets/flask"),
    ("https://github.com/pallets/flask/", "https://github.com/pallets/flask"),
    ("https://github.com/pallets/flask.git", "https://github.com/pallets/flask"),
    ("https://github.com/pallets/flask.git/", "https://github.com/pallets/flask"),
    ("HTTPS://GitHub.COM/Pallets/Flask", "https://github.com/pallets/flask"),
    ("  https://github.com/tiangolo/fastapi  ", "https://github.com/tiangolo/fastapi"),
    ("https://github.com/a-b/c_d.e", "https://github.com/a-b/c_d.e"),
    ("https://github.com/vercel/next.js", "https://github.com/vercel/next.js"),
    ("https://github.com/x/.github", "https://github.com/x/.github"),
]


@pytest.mark.parametrize(("raw", "canonical"), VALID, ids=[v[0].strip() for v in VALID])
def test_valid_urls_are_canonicalised(raw: str, canonical: str) -> None:
    assert validate_repo_url(raw, GITHUB).url == canonical


def test_canonicalisation_is_idempotent() -> None:
    for raw, canonical in VALID:
        once = validate_repo_url(raw, GITHUB).url
        assert validate_repo_url(once, GITHUB).url == once == canonical


def test_canonical_result_fields() -> None:
    result = validate_repo_url("https://github.com/Pallets/Flask.git", GITHUB)
    assert result == CanonicalRepoURL(host="github.com", owner="pallets", repo="flask")
    assert result.display_name == "pallets/flask"
    assert str(result) == "https://github.com/pallets/flask"


# ----------------------------------------------------------------------------- hostile URLs

HOSTILE: list[tuple[str, str, URLRejectReason]] = [
    # empty / size
    ("empty", "", R.EMPTY),
    ("whitespace only", "   ", R.EMPTY),
    ("oversized", "https://github.com/a/" + "b" * 300, R.TOO_LONG),
    # scheme
    ("plain http", "http://github.com/pallets/flask", R.SCHEME),
    ("git protocol", "git://github.com/pallets/flask", R.SCHEME),
    ("ssh url", "ssh://git@github.com/pallets/flask", R.SCHEME),
    ("scp-style ssh", "git@github.com:pallets/flask.git", R.SCHEME),
    ("file scheme", "file:///etc/passwd", R.SCHEME),
    ("javascript scheme", "javascript:alert(1)", R.SCHEME),
    ("ext transport", "ext::sh -c touch% /tmp/pwned", R.INVALID_CHARACTERS),
    ("scheme-relative", "//github.com/pallets/flask", R.SCHEME),
    ("no scheme", "github.com/pallets/flask", R.SCHEME),
    # userinfo
    ("username", "https://user@github.com/pallets/flask", R.USERINFO),
    ("username and token", "https://user:ghp_token@github.com/pallets/flask", R.USERINFO),
    ("userinfo host confusion", "https://github.com@evil.com/pallets/flask", R.USERINFO),
    # ports
    ("default port explicit", "https://github.com:443/pallets/flask", R.PORT),
    ("custom port", "https://github.com:8080/pallets/flask", R.PORT),
    ("empty port", "https://github.com:/pallets/flask", R.PORT),
    # IP literals in every notation
    ("ipv4 loopback", "https://127.0.0.1/pallets/flask", R.IP_LITERAL),
    ("ipv4 private", "https://10.0.0.1/pallets/flask", R.IP_LITERAL),
    ("cloud metadata", "https://169.254.169.254/latest/meta-data", R.IP_LITERAL),
    ("ipv4 short form", "https://127.1/pallets/flask", R.IP_LITERAL),
    ("ipv4 as integer", "https://2130706433/pallets/flask", R.IP_LITERAL),
    ("ipv4 hex", "https://0x7f.0.0.1/pallets/flask", R.IP_LITERAL),
    ("ipv4 octal", "https://0177.0.0.1/pallets/flask", R.IP_LITERAL),
    ("ipv6 loopback", "https://[::1]/pallets/flask", R.IP_LITERAL),
    ("ipv4-mapped ipv6", "https://[::ffff:127.0.0.1]/pallets/flask", R.IP_LITERAL),
    # host allowlist and lookalikes
    ("localhost", "https://localhost/pallets/flask", R.INVALID_HOST),
    ("suffix lookalike", "https://github.com.evil.com/pallets/flask", R.HOST_NOT_ALLOWED),
    ("prefix lookalike", "https://evilgithub.com/pallets/flask", R.HOST_NOT_ALLOWED),
    ("hyphen lookalike", "https://git-hub.com/pallets/flask", R.HOST_NOT_ALLOWED),
    ("wrong tld", "https://github.co/pallets/flask", R.HOST_NOT_ALLOWED),
    ("subdomain www", "https://www.github.com/pallets/flask", R.HOST_NOT_ALLOWED),
    ("subdomain api", "https://api.github.com/repos/pallets", R.HOST_NOT_ALLOWED),
    ("homoglyph unicode", "https://gith\u00fcb.com/pallets/flask", R.INVALID_CHARACTERS),
    ("punycode lookalike", "https://xn--githb-zra.com/pallets/flask", R.HOST_NOT_ALLOWED),
    ("trailing dot host", "https://github.com./pallets/flask", R.INVALID_HOST),
    ("other forge", "https://gitlab.com/pallets/flask", R.HOST_NOT_ALLOWED),
    # encoding tricks
    ("encoded dot in host", "https://github%2Ecom/pallets/flask", R.PERCENT_ENCODING),
    ("encoded traversal", "https://github.com/%2e%2e/pallets", R.PERCENT_ENCODING),
    ("encoded slash", "https://github.com/pallets%2Fflask", R.PERCENT_ENCODING),
    ("encoded at", "https://github.com%40evil.com/pallets/flask", R.PERCENT_ENCODING),
    ("backslash host confusion", "https://github.com\\@evil.com/a/b", R.INVALID_CHARACTERS),
    ("backslash in path", "https://github.com/pallets\\flask", R.INVALID_CHARACTERS),
    # control characters and whitespace
    ("embedded newline", "https://github.com/pallets/flask\nHost: evil", R.INVALID_CHARACTERS),
    ("embedded tab", "https://github.com/pal\tlets/flask", R.INVALID_CHARACTERS),
    ("embedded space", "https://github.com/pallets/fl ask", R.INVALID_CHARACTERS),
    ("null byte", "https://github.com/pallets/flask\x00", R.INVALID_CHARACTERS),
    # path shape
    ("no path", "https://github.com", R.INVALID_PATH),
    ("root path", "https://github.com/", R.INVALID_PATH),
    ("owner only", "https://github.com/pallets", R.INVALID_PATH),
    ("extra segments", "https://github.com/pallets/flask/tree/main", R.INVALID_PATH),
    ("empty owner", "https://github.com//flask", R.INVALID_PATH),
    ("double trailing slash", "https://github.com/pallets/flask//", R.INVALID_PATH),
    ("dot-dot traversal", "https://github.com/pallets/../flask", R.INVALID_PATH),
    ("dot segment", "https://github.com/./flask", R.INVALID_PATH),
    ("query string", "https://github.com/pallets/flask?tab=readme", R.QUERY_OR_FRAGMENT),
    ("fragment", "https://github.com/pallets/flask#readme", R.QUERY_OR_FRAGMENT),
    ("empty query", "https://github.com/pallets/flask?", R.QUERY_OR_FRAGMENT),
    # owner / repo names
    ("owner leading hyphen", "https://github.com/-pallets/flask", R.INVALID_OWNER),
    ("owner double hyphen", "https://github.com/pal--lets/flask", R.INVALID_OWNER),
    ("owner too long", "https://github.com/" + "a" * 40 + "/flask", R.INVALID_OWNER),
    ("owner with dot", "https://github.com/pal.lets/flask", R.INVALID_OWNER),
    ("repo only .git", "https://github.com/pallets/.git", R.INVALID_REPO),
    ("repo dot-dot via .git", "https://github.com/pallets/...git", R.INVALID_REPO),
    ("repo bad characters", "https://github.com/pallets/fl$ask", R.INVALID_REPO),
]


@pytest.mark.parametrize(
    ("raw", "reason"), [(h[1], h[2]) for h in HOSTILE], ids=[h[0] for h in HOSTILE]
)
def test_hostile_urls_are_rejected_with_reason(raw: str, reason: URLRejectReason) -> None:
    with pytest.raises(URLValidationError) as info:
        validate_repo_url(raw, GITHUB)
    assert info.value.reason is reason


def test_table_has_at_least_25_cases() -> None:
    assert len(VALID) + len(HOSTILE) >= 25


def test_error_message_does_not_echo_input() -> None:
    secret = "ghp_" + "x" * 36
    with pytest.raises(URLValidationError) as info:
        validate_repo_url(f"https://user:{secret}@github.com/pallets/flask", GITHUB)
    assert secret not in str(info.value)


# ------------------------------------------------------------------------ ALLOWED_HOSTS config


def test_default_allowlist_is_github_only() -> None:
    assert allowed_hosts_from_env({}) == DEFAULT_ALLOWED_HOSTS == frozenset({"github.com"})


def test_blank_allowed_hosts_falls_back_to_default() -> None:
    assert allowed_hosts_from_env({"ALLOWED_HOSTS": " , "}) == DEFAULT_ALLOWED_HOSTS


def test_allowed_hosts_parsed_from_env() -> None:
    env = {"ALLOWED_HOSTS": " GitHub.com , gitlab.com "}
    assert allowed_hosts_from_env(env) == frozenset({"github.com", "gitlab.com"})


@pytest.mark.parametrize("bad", ["127.0.0.1", "localhost", "github.com:443", "*.github.com"])
def test_allowed_hosts_rejects_invalid_entries(bad: str) -> None:
    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        allowed_hosts_from_env({"ALLOWED_HOSTS": bad})


def test_validator_reads_allowed_hosts_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_HOSTS", "gitlab.com")
    assert validate_repo_url("https://gitlab.com/group/project").url == (
        "https://gitlab.com/group/project"
    )
    with pytest.raises(URLValidationError) as info:
        validate_repo_url("https://github.com/pallets/flask")
    assert info.value.reason is R.HOST_NOT_ALLOWED


def test_explicit_allowlist_overrides_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOWED_HOSTS", "gitlab.com")
    assert validate_repo_url("https://github.com/pallets/flask", ["github.com"]).host == (
        "github.com"
    )


# ------------------------------------------------------------- DNS resolution (no network)


def test_public_resolution_is_accepted() -> None:
    result = ensure_public_resolution("github.com", lambda _: ["140.82.112.3", "2606:50c0::1"])
    assert result == ["140.82.112.3", "2606:50c0::1"]


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",  # loopback
        "10.1.2.3",  # RFC 1918
        "172.16.0.5",  # RFC 1918
        "192.168.1.1",  # RFC 1918
        "169.254.169.254",  # link-local / cloud metadata
        "100.64.0.1",  # CGNAT shared address space
        "0.0.0.0",  # unspecified  # noqa: S104 - test data, not a bind address
        "224.0.0.1",  # multicast
        "::1",  # IPv6 loopback
        "fe80::1%eth0",  # IPv6 link-local with zone id
        "fc00::1",  # IPv6 unique local
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
    ],
)
def test_non_public_resolution_is_rejected(address: str) -> None:
    with pytest.raises(URLValidationError) as info:
        ensure_public_resolution("github.com", lambda _: [address])
    assert info.value.reason is R.PRIVATE_ADDRESS


def test_one_private_address_among_public_ones_is_rejected() -> None:
    with pytest.raises(URLValidationError) as info:
        ensure_public_resolution("github.com", lambda _: ["140.82.112.3", "127.0.0.1"])
    assert info.value.reason is R.PRIVATE_ADDRESS


def test_resolution_failure_is_rejected() -> None:
    def fail(_: str) -> list[str]:
        raise OSError("no such host")

    with pytest.raises(URLValidationError) as info:
        ensure_public_resolution("github.com", fail)
    assert info.value.reason is R.UNRESOLVABLE


def test_empty_resolution_is_rejected() -> None:
    with pytest.raises(URLValidationError) as info:
        ensure_public_resolution("github.com", lambda _: [])
    assert info.value.reason is R.UNRESOLVABLE


def test_garbage_address_from_resolver_is_rejected() -> None:
    with pytest.raises(URLValidationError) as info:
        ensure_public_resolution("github.com", lambda _: ["not-an-ip"])
    assert info.value.reason is R.UNRESOLVABLE
