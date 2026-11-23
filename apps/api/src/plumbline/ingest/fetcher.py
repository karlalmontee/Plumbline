"""Hardened git fetch with commit pinning (spec section 11, prompt step 06).

The repository is hostile. We fetch it as data and never run anything it contains.

Flow (all inside one private temporary directory)::

    git init --template= repo          # empty template: no sample hooks are even copied
    git fetch --depth=1 <url> <ref>    # shallow; nothing is checked out yet
    git rev-parse FETCH_HEAD^{commit}  # ref -> full 40-hex SHA, BEFORE any file is materialised
    git checkout --detach <sha>        # working tree for exactly that commit
    ... caller reads files ...
    rm -rf <tempdir>                   # always, including on error or timeout

Hardening, and why:

Environment (the parent environment is NOT inherited; only PATH and OS essentials are copied):

* ``GIT_CONFIG_NOSYSTEM=1``, ``GIT_CONFIG_GLOBAL=<empty file>``, ``HOME``/``USERPROFILE``/
  ``XDG_CONFIG_HOME=<empty dir>``: no system, global or user config is read, so no hook path,
  filter driver, credential helper, fsmonitor command or alias from the host can run.
* ``GIT_ATTR_NOSYSTEM=1``: ignore system-wide gitattributes.
* ``GIT_ALLOW_PROTOCOL=https``: git refuses every other transport (file, ssh, git, ext, ...),
  including ones a repository might try to reach through submodules or redirects.
* ``GIT_PROTOCOL_FROM_USER=0``: transports flagged "user only" are refused.
* ``GIT_TERMINAL_PROMPT=0``, ``GCM_INTERACTIVE=never``: never block waiting for credentials.
* ``GIT_LFS_SKIP_SMUDGE=1``: never download LFS objects.
* ``LC_ALL=C``: stable, parseable messages.

Per-command ``-c`` overrides (highest precedence):

* ``core.hooksPath=<empty dir>``: no hooks, even if one were somehow present.
* ``core.fsmonitor=false``: fsmonitor can name an executable; disable it.
* ``core.symlinks=false``: symlinks are checked out as plain files holding the target path, so
  nothing in the snapshot can point outside it.
* ``core.protectNTFS=true``, ``core.protectHFS=true``: reject path tricks such as ``.git`` aliases.
* ``protocol.allow=never`` + ``protocol.<allowed>.allow=always``: belt and braces with
  ``GIT_ALLOW_PROTOCOL``.
* ``submodule.recurse=false``, ``fetch.recurseSubmodules=false`` (+ ``--no-recurse-submodules``):
  submodules are never fetched.
* ``credential.helper=``: no credential helpers.
* ``http.followRedirects=false``: never follow a redirect to another host.
* ``http.lowSpeedLimit=1000``, ``http.lowSpeedTime=30``: abort stalled transfers.
* ``transfer.fsckObjects=true``, ``fetch.fsckObjects=true``: reject malformed objects.
* ``gc.auto=0``, ``maintenance.auto=false``: no background maintenance processes.

No filter driver is configured anywhere (no system/global config is read), so a repository's
``.gitattributes`` naming ``filter=lfs`` or any other driver cannot make git run a command.

Caps: a wall-clock deadline covers every git invocation, and the temp directory size is polled
while git runs and checked again after fetch and after checkout. Exceeding either kills git and
removes the directory.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from plumbline.security.url_validator import CanonicalRepoURL, Resolver, ensure_public_resolution

logger = logging.getLogger(__name__)

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# Branch/tag names or full SHAs. No leading '-' or '/', no '..', '@{', '//', ':', '+', '~', '^',
# whitespace or trailing '/' / '.'. Anything else is rejected before git sees it.
_REF_RE = re.compile(r"^(?![-/])(?!.*\.\.)(?!.*@\{)(?!.*//)[A-Za-z0-9._/-]{1,200}(?<![./])$")

_DEFAULT_TIMEOUT_SECONDS = 120.0
_DEFAULT_MAX_REPO_MB = 200


class FetchFailure(StrEnum):
    INVALID_REF = "invalid_ref"
    INVALID_REMOTE = "invalid_remote"
    REF_NOT_FOUND = "ref_not_found"
    TIMEOUT = "timeout"
    OVERSIZE = "oversize"
    GIT_FAILED = "git_failed"


class FetchError(Exception):
    """Fetching failed. ``reason`` is stable; ``detail`` (git stderr tail) is for logs only."""

    def __init__(self, reason: FetchFailure, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.detail = detail


@dataclass(frozen=True, slots=True)
class FetchLimits:
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS
    max_bytes: int = _DEFAULT_MAX_REPO_MB * 1024 * 1024
    poll_interval: float = 0.2

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> FetchLimits:
        source = os.environ if env is None else env
        mb = int(source.get("MAX_REPO_MB", str(_DEFAULT_MAX_REPO_MB)))
        seconds = float(source.get("FETCH_TIMEOUT_SECONDS", str(_DEFAULT_TIMEOUT_SECONDS)))
        if mb <= 0 or seconds <= 0:
            raise ValueError("MAX_REPO_MB and FETCH_TIMEOUT_SECONDS must be positive")
        return cls(timeout_seconds=seconds, max_bytes=mb * 1024 * 1024)


@dataclass(frozen=True, slots=True)
class Snapshot:
    """A checked-out working tree pinned to one commit. Valid only inside the context manager."""

    path: Path
    commit_sha: str
    ref: str
    remote: str


def validate_ref(ref: str) -> str:
    if not _REF_RE.fullmatch(ref):
        raise FetchError(FetchFailure.INVALID_REF, "Ref is not a valid branch, tag or commit SHA.")
    return ref


# --------------------------------------------------------------------------------- internals


def _hardening_config(hooks_dir: Path, protocol: str) -> list[str]:
    settings = [
        f"core.hooksPath={hooks_dir.as_posix()}",
        "core.fsmonitor=false",
        "core.symlinks=false",
        "core.protectNTFS=true",
        "core.protectHFS=true",
        "protocol.allow=never",
        f"protocol.{protocol}.allow=always",
        "submodule.recurse=false",
        "fetch.recurseSubmodules=false",
        "credential.helper=",
        "http.followRedirects=false",
        "http.lowSpeedLimit=1000",
        "http.lowSpeedTime=30",
        "transfer.fsckObjects=true",
        "fetch.fsckObjects=true",
        "gc.auto=0",
        "maintenance.auto=false",
        "advice.detachedHead=false",
    ]
    args: list[str] = []
    for setting in settings:
        args += ["-c", setting]
    return args


_INHERITED_ENV = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC")


def _git_env(home: Path, empty_config: Path, protocol: str) -> dict[str, str]:
    env = {key: os.environ[key] for key in _INHERITED_ENV if key in os.environ}
    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "XDG_CONFIG_HOME": str(home),
            "TMPDIR": str(home),
            "TEMP": str(home),
            "TMP": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(empty_config),
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": protocol,
            "GIT_PROTOCOL_FROM_USER": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "LC_ALL": "C",
        }
    )
    return env


def _tree_size(root: Path, limit: int) -> int:
    """Total size of regular files under ``root`` without following symlinks.

    Stops early once ``limit`` is exceeded.
    """
    total = 0
    stack = [str(root)]
    while stack:
        current = stack.pop()
        try:
            entries = os.scandir(current)
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    else:
                        total += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                if total > limit:
                    return total
    return total


def _kill(proc: subprocess.Popen[bytes]) -> None:
    if sys.platform != "win32":
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()
    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        logger.warning("git process %s did not exit after kill", proc.pid)


def _remove_tree(path: Path) -> None:
    def make_writable_and_retry(func: object, target: str, _exc: BaseException) -> None:
        os.chmod(target, stat.S_IWRITE)  # git marks object files read-only (matters on Windows)
        if callable(func):
            func(target)

    for attempt in range(5):
        if not path.exists():
            return
        try:
            shutil.rmtree(path, onexc=make_writable_and_retry)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.2 * (attempt + 1))  # a killed child may still hold a handle briefly
    shutil.rmtree(path, ignore_errors=True)
    if path.exists():
        logger.error("failed to remove fetch temp dir %s", path)


def _classify_fetch_error(stderr: str) -> FetchFailure:
    lowered = stderr.lower()
    markers = ("couldn't find remote ref", "not our ref", "no such remote ref", "unadvertised")
    if any(m in lowered for m in markers):
        return FetchFailure.REF_NOT_FOUND
    return FetchFailure.GIT_FAILED


class _Git:
    def __init__(
        self,
        git_cmd: Sequence[str],
        base_dir: Path,
        protocol: str,
        limits: FetchLimits,
    ) -> None:
        self.git_cmd = list(git_cmd)
        self.base_dir = base_dir
        self.limits = limits
        self.deadline = time.monotonic() + limits.timeout_seconds
        home = base_dir / "home"
        hooks = base_dir / "no-hooks"
        home.mkdir()
        hooks.mkdir()
        empty_config = home / "empty.gitconfig"
        empty_config.touch()
        self.env = _git_env(home, empty_config, protocol)
        self.config = _hardening_config(hooks, protocol)

    def check_size(self) -> None:
        size = _tree_size(self.base_dir, self.limits.max_bytes)
        if size > self.limits.max_bytes:
            raise FetchError(
                FetchFailure.OVERSIZE,
                f"Repository exceeds the size cap of {self.limits.max_bytes} bytes.",
            )

    def run(self, *args: str, cwd: Path | None = None) -> str:
        if time.monotonic() >= self.deadline:
            raise FetchError(FetchFailure.TIMEOUT, "Fetch exceeded its time limit.")
        cmd = [*self.git_cmd, *self.config, *args]
        # Fixed argv (no shell); every user-controlled value is validated before reaching here.
        proc = subprocess.Popen(  # noqa: S603
            cmd,
            cwd=cwd,
            env=self.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=sys.platform != "win32",
        )
        while True:
            remaining = self.deadline - time.monotonic()
            try:
                out, err = proc.communicate(
                    timeout=max(0.01, min(self.limits.poll_interval, remaining))
                )
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() >= self.deadline:
                    _kill(proc)
                    raise FetchError(
                        FetchFailure.TIMEOUT, "Fetch exceeded its time limit."
                    ) from None
                try:
                    self.check_size()
                except FetchError:
                    _kill(proc)
                    raise
        stderr = err.decode("utf-8", "replace")
        if proc.returncode != 0:
            failure = _classify_fetch_error(stderr) if "fetch" in args else FetchFailure.GIT_FAILED
            message = (
                "Ref not found in the remote repository."
                if failure is FetchFailure.REF_NOT_FOUND
                else f"git {args[0] if args else ''} failed with exit code {proc.returncode}."
            )
            raise FetchError(failure, message, detail=stderr[-500:])
        return out.decode("utf-8", "replace")


# ------------------------------------------------------------------------------- public API


def resolve_remote_ref(
    remote: str,
    ref: str | None = None,
    *,
    allowed_protocol: str = "https",
    limits: FetchLimits | None = None,
    work_root: Path | None = None,
    git_cmd: Sequence[str] = ("git",),
) -> str:
    """Resolve ``ref`` (default: ``HEAD``) on ``remote`` to a 40-char commit SHA without cloning.

    If ``ref`` is already a 40-char lowercase commit SHA it is returned directly.
    """
    if not re.fullmatch(r"[a-z]+", allowed_protocol) or not remote.startswith(
        f"{allowed_protocol}://"
    ):
        raise FetchError(FetchFailure.INVALID_REMOTE, "Remote does not use the allowed protocol.")
    wanted = "HEAD" if ref is None else validate_ref(ref)
    if SHA_RE.fullmatch(wanted):
        return wanted

    limits = limits or FetchLimits.from_env()
    base_dir = Path(tempfile.mkdtemp(prefix="plumbline-ls-", dir=work_root))
    try:
        git = _Git(git_cmd, base_dir, allowed_protocol, limits)
        out = git.run("ls-remote", "--end-of-options", remote, wanted)
    finally:
        _remove_tree(base_dir)

    candidates: list[tuple[str, str]] = []
    for line in out.splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and SHA_RE.fullmatch(parts[0].strip()):
            candidates.append((parts[0].strip(), parts[1].strip()))
    if not candidates:
        raise FetchError(FetchFailure.REF_NOT_FOUND, "Ref not found in the remote repository.")
    # Prefer peeled tag commit (refs/tags/v1^{}) when present.
    for sha, refname in candidates:
        if refname.endswith("^{}"):
            return sha
    return candidates[0][0]


@contextmanager
def fetch_from(
    remote: str,
    ref: str | None = None,
    *,
    allowed_protocol: str = "https",
    limits: FetchLimits | None = None,
    work_root: Path | None = None,
    git_cmd: Sequence[str] = ("git",),
    history_depth: int = 1,
    partial_clone: bool = False,
) -> Iterator[Snapshot]:
    """Low-level hardened fetch of ``remote`` at ``ref`` (default: the remote's HEAD).

    The caller must already have validated ``remote``; production code should use
    ``fetch_snapshot``. ``allowed_protocol`` exists so tests can use a local ``file://`` fixture
    offline; it is the only transport git will accept for this call.

    Set ``history_depth > 1`` (for example ``500``) to fetch a bounded commit-history window;
    set ``partial_clone=True`` to pass ``--filter=blob:none`` so only commits/trees are fetched
    for history (blobs for the checked-out commit are fetched on checkout).
    """
    if not re.fullmatch(r"[a-z]+", allowed_protocol) or not remote.startswith(
        f"{allowed_protocol}://"
    ):
        raise FetchError(FetchFailure.INVALID_REMOTE, "Remote does not use the allowed protocol.")
    if history_depth < 1:
        raise ValueError("history_depth must be >= 1")
    wanted = "HEAD" if ref is None else validate_ref(ref)
    limits = limits or FetchLimits.from_env()

    base_dir = Path(tempfile.mkdtemp(prefix="plumbline-fetch-", dir=work_root))
    try:
        git = _Git(git_cmd, base_dir, allowed_protocol, limits)
        repo = base_dir / "repo"
        git.run("init", "--quiet", "--template=", str(repo))
        fetch_args = [
            "fetch",
            "--quiet",
            f"--depth={history_depth}",
            "--no-tags",
            "--no-recurse-submodules",
        ]
        if partial_clone:
            fetch_args.append("--filter=blob:none")
        fetch_args.extend(["--end-of-options", remote, wanted])
        git.run(*fetch_args, cwd=repo)
        sha = git.run("rev-parse", "--verify", "--end-of-options", "FETCH_HEAD^{commit}", cwd=repo)
        sha = sha.strip()
        if not SHA_RE.fullmatch(sha):
            raise FetchError(FetchFailure.GIT_FAILED, "Could not resolve ref to a commit SHA.")
        if SHA_RE.fullmatch(wanted) and sha != wanted:
            raise FetchError(
                FetchFailure.GIT_FAILED, "Fetched commit does not match requested SHA."
            )
        git.check_size()
        git.run("checkout", "--quiet", "--detach", sha, cwd=repo)
        git.check_size()
        yield Snapshot(path=repo, commit_sha=sha, ref=wanted, remote=remote)
    finally:
        _remove_tree(base_dir)


@contextmanager
def fetch_snapshot(
    repo: CanonicalRepoURL,
    ref: str | None = None,
    *,
    limits: FetchLimits | None = None,
    resolve: Resolver | None = None,
    work_root: Path | None = None,
    history_depth: int = 1,
    partial_clone: bool = False,
) -> Iterator[Snapshot]:
    """Fetch a validated GitHub repository over HTTPS, pinned to a commit SHA.

    Re-checks DNS immediately before fetching so a host that resolves to a private address is
    never contacted.
    """
    ensure_public_resolution(repo.host, resolve)
    with fetch_from(
        repo.url,
        ref,
        allowed_protocol="https",
        limits=limits,
        work_root=work_root,
        history_depth=history_depth,
        partial_clone=partial_clone,
    ) as snapshot:
        yield snapshot
