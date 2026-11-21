"""Tests for secret scanning, redaction, secret-file skipping and log filtering (step 08).

False-positive behaviour is documented directly in the test names.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from plumbline.ingest.scanner import SkipReason, scan_snapshot
from plumbline.security.secrets import (
    REDACTED,
    SecretRedactingFilter,
    find_secrets,
    install_secret_log_filter,
    is_secret_file,
    redact,
    shannon_entropy,
)

# Synthetic tokens assembled at runtime so static secret scanners never flag this test file.
FAKE_GH_PAT = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
FAKE_AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"
FAKE_OPENAI_KEY = "sk-" + "aBcDeFgHiJkLmNoPqRsTuVwXyZ012345"
FAKE_GOOGLE_KEY = "AIza" + "SyDaGmWKa4JsXZ-HjGw7ISLn_3namBGewQe"
FAKE_SLACK_TOKEN = "xoxb-" + "123456789012-1234567890123-aBcDeFgHiJkLmNoPqRsTuVwX"
FAKE_JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4ifQ"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)
FAKE_PEM_KEY = (
    "-----BEGIN RSA PRIVATE KEY-----\n"
    "MIIEowIBAAKCAQEA7V5examplekeymaterial1234567890\n"
    "-----END RSA PRIVATE KEY-----"
)
FAKE_HIGH_ENTROPY = "k9Xm2Pq7Rv4Wt8Yz1Bn5Df3Gh6Jk0Lm9"


# ------------------------------------------------------------------ common token formats


@pytest.mark.parametrize(
    ("name", "sample", "secret_piece"),
    [
        ("github_pat", f"token = '{FAKE_GH_PAT}'", FAKE_GH_PAT),
        ("aws_access_key", f"AWS_ACCESS_KEY_ID={FAKE_AWS_KEY}", FAKE_AWS_KEY),
        ("openai_key", f"OPENAI_API_KEY={FAKE_OPENAI_KEY}", FAKE_OPENAI_KEY),
        ("google_api_key", f"MAPS_KEY={FAKE_GOOGLE_KEY}", FAKE_GOOGLE_KEY),
        ("slack_token", f"SLACK_BOT_TOKEN={FAKE_SLACK_TOKEN}", FAKE_SLACK_TOKEN),
        ("jwt_token", f"jwt = '{FAKE_JWT}'", FAKE_JWT),
        ("private_key_block", FAKE_PEM_KEY, "MIIEowIBAAKCAQEA7V5"),
        ("bearer_header", f"Authorization: Bearer {FAKE_HIGH_ENTROPY}", FAKE_HIGH_ENTROPY),
        ("url_credentials", "https://deploy:S3cr3tP@ssw0rd@example.com/repo", "deploy:S3cr3tP"),
        ("high_entropy_assignment", f"api_secret = '{FAKE_HIGH_ENTROPY}'", FAKE_HIGH_ENTROPY),
        ("standalone_high_entropy", f"raw = {FAKE_HIGH_ENTROPY}", FAKE_HIGH_ENTROPY),
    ],
    ids=lambda x: x if isinstance(x, str) and len(x) < 30 else None,
)
def test_common_secret_formats_are_redacted(name: str, sample: str, secret_piece: str) -> None:
    assert find_secrets(sample), f"expected finding for {name}"
    result = redact(sample)
    assert secret_piece not in result
    assert REDACTED in result


# -------------------------------------------------- false-positive behaviour (documented)


def test_false_positive_sha256_commit_or_content_hash_is_not_redacted() -> None:
    sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    text = f"content_hash = '{sha256}'"
    assert redact(text) == text


def test_false_positive_sha1_git_commit_sha_is_not_redacted() -> None:
    sha1 = "2c3a005b53d446f80cce9ba3e92dc953e85a1a9b"
    text = f"commit_sha = '{sha1}'"
    assert redact(text) == text


def test_false_positive_uuid_is_not_redacted() -> None:
    uid = "550e8400-e29b-41d4-a716-446655440000"
    text = f"request_id = '{uid}'"
    assert redact(text) == text


def test_false_positive_placeholder_secret_value_is_not_redacted() -> None:
    text = "API_SECRET = 'your_api_key_placeholder_here'"
    assert redact(text) == text


def test_false_positive_normal_python_code_and_identifiers_are_not_redacted() -> None:
    code = (
        "def validate_and_canonicalize_repository_url(url: str) -> str:\n"
        "    return 'https://github.com/pallets/flask'\n"
    )
    assert redact(code) == code


def test_shannon_entropy_distinguishes_low_from_high_randomness() -> None:
    assert shannon_entropy("aaaaaaaaaaaa") == 0.0
    assert shannon_entropy(FAKE_HIGH_ENTROPY) > 4.3


# --------------------------------------------------------------- secret files skipped


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        "config/.env.production",
        "certs/server.key",
        "certs/ca.pem",
        "certs/root.crt",
        "certs/bundle.p12",
        "certs/client.cer",
        "ssh/id_rsa",
        "ssh/id_ed25519",
    ],
)
def test_secret_files_are_classified_for_skipping(path: str) -> None:
    assert is_secret_file(path)


@pytest.mark.parametrize("path", [".env.example", ".env.sample", "src/app.py", "README.md"])
def test_non_secret_and_env_example_files_are_not_skipped(path: str) -> None:
    assert not is_secret_file(path)


def test_scanner_skips_env_keys_and_certs_entirely(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
    (tmp_path / ".env").write_text(f"TOKEN={FAKE_GH_PAT}\n", encoding="utf-8", newline="\n")
    (tmp_path / ".env.example").write_text("TOKEN=changeme\n", encoding="utf-8", newline="\n")
    (tmp_path / "server.key").write_text(FAKE_PEM_KEY, encoding="utf-8", newline="\n")
    (tmp_path / "cert.crt").write_text("CERTIFICATE\n", encoding="utf-8", newline="\n")

    report = scan_snapshot(tmp_path)

    assert [f.path for f in report.allowed] == [".env.example", "app.py"]
    assert {s.path: s.reason for s in report.skipped} == {
        ".env": SkipReason.SECRET_FILE,
        "cert.crt": SkipReason.SECRET_FILE,
        "server.key": SkipReason.SECRET_FILE,
    }


# ------------------------------------------------------------ log filter proves no leaks


def test_secret_in_fixture_never_appears_in_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fixture = tmp_path / "leaky.py"
    fixture.write_text(
        f"GH_TOKEN = '{FAKE_GH_PAT}'\nAWS_KEY = '{FAKE_AWS_KEY}'\n",
        encoding="utf-8",
        newline="\n",
    )

    test_logger = logging.getLogger("plumbline.test.redaction")
    test_logger.setLevel(logging.INFO)
    log_filter = install_secret_log_filter("plumbline.test.redaction")
    caplog.handler.addFilter(log_filter)
    try:
        content = fixture.read_text(encoding="utf-8")
        test_logger.info("Loaded fixture content: %s", content)
        test_logger.warning("Direct token=%s", FAKE_HIGH_ENTROPY)
        try:
            raise ValueError(f"failed while parsing {FAKE_OPENAI_KEY}")
        except ValueError:
            test_logger.exception("Parser error")
    finally:
        test_logger.removeFilter(log_filter)
        caplog.handler.removeFilter(log_filter)

    output = caplog.text
    assert FAKE_GH_PAT not in output
    assert FAKE_AWS_KEY not in output
    assert FAKE_HIGH_ENTROPY not in output
    assert FAKE_OPENAI_KEY not in output
    assert REDACTED in output


def test_install_secret_log_filter_is_idempotent() -> None:
    name = "plumbline.test.idempotent"
    first = install_secret_log_filter(name)
    second = install_secret_log_filter(name)
    assert first is second
    logger = logging.getLogger(name)
    assert sum(isinstance(f, SecretRedactingFilter) for f in logger.filters) == 1
    logger.removeFilter(first)
