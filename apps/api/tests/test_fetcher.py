"""Offline tests for the hardened fetcher (prompt step 06).

Every test builds a local origin repository with git and fetches it over ``file://``. No network.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import pytest

from plumbline.ingest.fetcher import (
    FetchError,
    FetchFailure,
    FetchLimits,
    _git_env,
    _hardening_config,
    fetch_from,
    fetch_snapshot,
    validate_ref,
)
from plumbline.security.url_validator import (
    CanonicalRepoURL,
    URLRejectReason,
    URLValidationError,
)

FAST = FetchLimits(timeout_seconds=60, max_bytes=50 * 1024 * 1024)
GIT_IDENTITY = [
    "-c",
    "user.name=Fixture",
    "-c",
    "user.email=fixture@example.invalid",
    "-c",
    "commit.gpgsign=false",
]


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(  # noqa: S603 - test fixture setup with fixed git arguments
        ["git", *GIT_IDENTITY, *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def commit_file(repo: Path, name: str, content: str | bytes, message: str) -> str:
    target = repo / name
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")
    git(repo, "add", "--", name)
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@dataclass
class Origin:
    path: Path
    url: str
    first_sha: str
    head_sha: str


@pytest.fixture
def origin(tmp_path: Path) -> Origin:
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    first = commit_file(repo, "app.py", "print('v1')\n", "v1")
    git(repo, "tag", "v1")
    head = commit_file(repo, "app.py", "print('v2')\n", "v2")
    return Origin(path=repo, url=repo.as_uri(), first_sha=first, head_sha=head)


@pytest.fixture
def work_root(tmp_path: Path) -> Path:
    root = tmp_path / "work"
    root.mkdir()
    return root


def assert_cleaned(work_root: Path) -> None:
    assert list(work_root.iterdir()) == []


# ---------------------------------------------------------------------- ref -> SHA pinning


def test_default_ref_pins_remote_head(origin: Origin, work_root: Path) -> None:
    with fetch_from(origin.url, allowed_protocol="file", limits=FAST, work_root=work_root) as snap:
        assert snap.commit_sha == origin.head_sha
        assert snap.ref == "HEAD"
        assert (snap.path / "app.py").read_text(encoding="utf-8") == "print('v2')\n"
    assert_cleaned(work_root)


def test_branch_ref_pins_branch_tip(origin: Origin, work_root: Path) -> None:
    with fetch_from(
        origin.url, "main", allowed_protocol="file", limits=FAST, work_root=work_root
    ) as snap:
        assert snap.commit_sha == origin.head_sha


def test_tag_ref_pins_tagged_commit(origin: Origin, work_root: Path) -> None:
    with fetch_from(
        origin.url, "v1", allowed_protocol="file", limits=FAST, work_root=work_root
    ) as snap:
        assert snap.commit_sha == origin.first_sha
        assert (snap.path / "app.py").read_text(encoding="utf-8") == "print('v1')\n"


def test_full_sha_ref_pins_exact_commit(origin: Origin, work_root: Path) -> None:
    with fetch_from(
        origin.url, origin.first_sha, allowed_protocol="file", limits=FAST, work_root=work_root
    ) as snap:
        assert snap.commit_sha == origin.first_sha
        assert (snap.path / "app.py").read_text(encoding="utf-8") == "print('v1')\n"


def test_snapshot_is_shallow(origin: Origin, work_root: Path) -> None:
    with fetch_from(origin.url, allowed_protocol="file", limits=FAST, work_root=work_root) as snap:
        assert git(snap.path, "rev-list", "--count", "HEAD") == "1"


def test_pin_does_not_move_when_origin_advances(origin: Origin, work_root: Path) -> None:
    with fetch_from(origin.url, allowed_protocol="file", limits=FAST, work_root=work_root) as snap:
        commit_file(origin.path, "app.py", "print('v3')\n", "v3")
        assert snap.commit_sha == origin.head_sha
        assert (snap.path / "app.py").read_text(encoding="utf-8") == "print('v2')\n"


# ---------------------------------------------------------------------- cleanup on errors


def test_missing_ref_fails_and_cleans_up(origin: Origin, work_root: Path) -> None:
    with (
        pytest.raises(FetchError) as info,
        fetch_from(
            origin.url, "does-not-exist", allowed_protocol="file", limits=FAST, work_root=work_root
        ),
    ):
        pass
    assert info.value.reason is FetchFailure.REF_NOT_FOUND
    assert_cleaned(work_root)


def test_unreachable_remote_fails_and_cleans_up(tmp_path: Path, work_root: Path) -> None:
    missing = (tmp_path / "nope").as_uri()
    with (
        pytest.raises(FetchError) as info,
        fetch_from(missing, allowed_protocol="file", limits=FAST, work_root=work_root),
    ):
        pass
    assert info.value.reason is FetchFailure.GIT_FAILED
    assert_cleaned(work_root)


def test_exception_in_caller_still_cleans_up(origin: Origin, work_root: Path) -> None:
    seen: list[Path] = []
    with (
        pytest.raises(RuntimeError, match="boom"),
        fetch_from(origin.url, allowed_protocol="file", limits=FAST, work_root=work_root) as snap,
    ):
        seen.append(snap.path)
        raise RuntimeError("boom")
    assert seen
    assert not seen[0].exists()
    assert_cleaned(work_root)


# ------------------------------------------------------------------------- timeout and size


def test_timeout_kills_git_and_cleans_up(origin: Origin, work_root: Path) -> None:
    # Stand-in for a hung git: a process that sleeps far past the deadline.
    slow_git = (sys.executable, "-c", "import time; time.sleep(60)")
    limits = FetchLimits(timeout_seconds=1.0, max_bytes=FAST.max_bytes)
    started = time.monotonic()
    with (
        pytest.raises(FetchError) as info,
        fetch_from(
            origin.url,
            allowed_protocol="file",
            limits=limits,
            work_root=work_root,
            git_cmd=slow_git,
        ),
    ):
        pass
    assert info.value.reason is FetchFailure.TIMEOUT
    assert time.monotonic() - started < 15
    assert_cleaned(work_root)


def test_oversize_repository_aborts_and_cleans_up(origin: Origin, work_root: Path) -> None:
    commit_file(origin.path, "blob.bin", os.urandom(3 * 1024 * 1024), "big incompressible blob")
    limits = FetchLimits(timeout_seconds=60, max_bytes=1024 * 1024)
    with (
        pytest.raises(FetchError) as info,
        fetch_from(origin.url, allowed_protocol="file", limits=limits, work_root=work_root),
    ):
        pass
    assert info.value.reason is FetchFailure.OVERSIZE
    assert_cleaned(work_root)


def test_limits_from_env() -> None:
    limits = FetchLimits.from_env({"MAX_REPO_MB": "5", "FETCH_TIMEOUT_SECONDS": "9"})
    assert limits.max_bytes == 5 * 1024 * 1024
    assert limits.timeout_seconds == 9.0
    with pytest.raises(ValueError, match="positive"):
        FetchLimits.from_env({"MAX_REPO_MB": "0"})


# --------------------------------------------------------------- input and protocol checks


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "-oops",
        "--upload-pack=touch /tmp/pwned",
        "main:refs/heads/evil",
        "+main",
        "a..b",
        "@{-1}",
        "main@{upstream}",
        "with space",
        "refs//heads",
        "/abs",
        "trailing/",
        "trailing.",
        "HEAD~1",
        "HEAD^",
        "x" * 201,
    ],
)
def test_invalid_refs_rejected_before_git_runs(ref: str, origin: Origin, work_root: Path) -> None:
    with (
        pytest.raises(FetchError) as info,
        fetch_from(origin.url, ref, allowed_protocol="file", limits=FAST, work_root=work_root),
    ):
        pass
    assert info.value.reason is FetchFailure.INVALID_REF
    assert_cleaned(work_root)


@pytest.mark.parametrize("ref", ["main", "v1.2.3", "release/2024-01", "a" * 40, "feature_x"])
def test_valid_refs_accepted(ref: str) -> None:
    assert validate_ref(ref) == ref


def test_remote_must_match_allowed_protocol(origin: Origin, work_root: Path) -> None:
    with pytest.raises(FetchError) as info, fetch_from(origin.url, work_root=work_root):
        pass  # default protocol is https; a file:// remote is refused
    assert info.value.reason is FetchFailure.INVALID_REMOTE
    assert_cleaned(work_root)


def test_git_itself_refuses_disallowed_transport(origin: Origin, work_root: Path) -> None:
    # Bypass our prefix check by declaring "https" while git sees a file:// URL through an
    # insteadOf rewrite would be one route; simpler: give git a file:// remote with only https
    # allowed by running the hardened env directly.
    home = work_root / "h"
    home.mkdir()
    cfg = home / "c"
    cfg.touch()
    env = _git_env(home, cfg, "https")
    result = subprocess.run(  # noqa: S603
        ["git", *_hardening_config(home, "https"), "ls-remote", "--end-of-options", origin.url],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "transport 'file' not allowed" in result.stderr


def test_dns_to_private_address_blocks_fetch(work_root: Path) -> None:
    repo = CanonicalRepoURL(host="github.com", owner="pallets", repo="flask")
    with (
        pytest.raises(URLValidationError) as info,
        fetch_snapshot(repo, resolve=lambda _: ["127.0.0.1"], work_root=work_root),
    ):
        pass
    assert info.value.reason is URLRejectReason.PRIVATE_ADDRESS
    assert_cleaned(work_root)


# -------------------------------------------------- nothing from the host config or repo runs


def test_hardened_env_does_not_inherit_parent_environment(tmp_path: Path) -> None:
    os.environ["PLUMBLINE_PARENT_TEST_VAR"] = "leak"
    try:
        env = _git_env(tmp_path, tmp_path / "c", "https")
    finally:
        del os.environ["PLUMBLINE_PARENT_TEST_VAR"]
    assert "PLUMBLINE_PARENT_TEST_VAR" not in env
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_LFS_SKIP_SMUDGE"] == "1"


def test_hostile_global_config_hooks_and_filters_never_run(
    origin: Origin, tmp_path: Path, work_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "pwned"
    m = marker.as_posix()
    hooks = tmp_path / "evil-hooks"
    hooks.mkdir()
    hook = hooks / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch '{m}'\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    evil_config = tmp_path / "evil.gitconfig"
    evil_config.write_text(
        f"[core]\n\thooksPath = {hooks.as_posix()}\n"
        f"[filter \"evil\"]\n\tsmudge = touch '{m}' && cat\n",
        encoding="utf-8",
    )
    commit_file(origin.path, ".gitattributes", "*.py filter=evil\n", "hostile attributes")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(evil_config))

    # Control: an ordinary clone with this host config DOES run the hook/filter.
    subprocess.run(  # noqa: S603
        ["git", "clone", "-q", origin.url, str(tmp_path / "control")],  # noqa: S607
        check=True,
        capture_output=True,
    )
    assert marker.exists(), "control clone should have triggered the trap"
    marker.unlink()

    with fetch_from(origin.url, allowed_protocol="file", limits=FAST, work_root=work_root) as snap:
        assert (snap.path / "app.py").read_text(encoding="utf-8") == "print('v2')\n"
    assert not marker.exists()
    assert_cleaned(work_root)


def test_symlinks_are_checked_out_as_plain_files(origin: Origin, work_root: Path) -> None:
    # Commit a symlink object pointing outside the repo without needing OS symlink support.
    blob = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],  # noqa: S607
        cwd=origin.path,
        input="../../../etc/passwd",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    git(origin.path, "update-index", "--add", "--cacheinfo", f"120000,{blob},escape")
    git(origin.path, "commit", "-q", "-m", "symlink")
    with fetch_from(origin.url, allowed_protocol="file", limits=FAST, work_root=work_root) as snap:
        link = snap.path / "escape"
        assert not link.is_symlink()
        assert link.read_text(encoding="utf-8") == "../../../etc/passwd"
