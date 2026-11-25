"""Unit tests for deterministic claim verification (step 31)."""

from __future__ import annotations

from pathlib import Path

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn
from plumbline.db.store import Store
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.llm import (
    Claim,
    ClaimCitation,
    ClaimKind,
    GraphEdgeClaim,
    StructuredAnswer,
)
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.verifier import (
    ClaimVerifier,
    VerificationFailureCode,
    VerificationStatus,
)

PY_BASIC_ROOT = Path(__file__).resolve().parents[3] / "fixtures" / "py_basic"
PINNED_SHA = "f" * 40
STALE_SHA = "1" * 40


def _index_dir(root: Path) -> tuple[Store, int, ClaimVerifier]:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/verify", display_name="owner/verify")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha=PINNED_SHA,
            parser_version="0.6.0",
            config_hash="cfg-verify",
        )
    )
    report = scan_snapshot(root, ScanLimits())
    file_ins = [
        FileIn(
            revision_id=rev.id,
            path=af.path,
            language=af.language,
            size_bytes=af.size_bytes,
            content_hash=af.content_hash,
        )
        for af in report.allowed
    ] + [
        FileIn(
            revision_id=rev.id,
            path=sf.path,
            language=None,
            size_bytes=0,
            skip_reason=sf.reason,
        )
        for sf in report.skipped
    ]
    store.save_files_atomic(rev.id, file_ins)

    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(root, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, root, report.allowed, results, edges)

    verifier = ClaimVerifier(store, rev.id, snapshot_root=root)
    return store, rev.id, verifier


def test_verified_claim_with_identifier_symbol_containment_and_backed_edge() -> None:
    _store, _rev_id, verifier = _index_dir(PY_BASIC_ROOT)

    answer = StructuredAnswer(
        answer_summary="AuthService.login calls normalize and formats the token.",
        claims=[
            Claim(
                id="c1",
                text="AuthService.login calls normalize on the username.",
                kind=ClaimKind.FACT,
                citations=[
                    ClaimCitation(
                        revision=PINNED_SHA,
                        path="pkg/service.py",
                        start_line=15,
                        end_line=18,
                        symbol="pkg.service.AuthService.login",
                    )
                ],
                # AuthService.login is confirmed via symbol-span containment (lines 12..19),
                # while normalize appears directly in lines 15..18.
                identifiers=["pkg.service.AuthService.login", "normalize"],
                edge_claims=[
                    GraphEdgeClaim(
                        source="pkg.service.AuthService.login",
                        target="pkg.service.AuthService.login.normalize",
                        edge_type="CALLS",
                    )
                ],
            ),
            Claim(
                id="c2",
                text="Callers likely verify the issued token string downstream.",
                kind=ClaimKind.INFERENCE,
            ),
            Claim(
                id="c3",
                text="No OAuth2 provider was found in the repository.",
                kind=ClaimKind.NOT_FOUND,
            ),
        ],
        searched=["oauth2"],
    )

    verified = verifier.verify_answer(answer)
    assert verified.status_counts == {
        "verified": 1,
        "partial": 0,
        "inference": 1,
        "unverified": 0,
        "not_found": 1,
    }
    c1 = verified.claims[0]
    assert c1.status is VerificationStatus.VERIFIED
    assert c1.failures == ()
    assert len(c1.edge_evidence) == 1
    assert c1.edge_evidence[0].origin == "resolver"
    assert c1.edge_evidence[0].confidence > 0.0
    assert verified.claims[1].status is VerificationStatus.INFERENCE
    assert verified.claims[2].status is VerificationStatus.NOT_FOUND


def test_stale_commit_is_rejected_as_unverified() -> None:
    _store, _rev_id, verifier = _index_dir(PY_BASIC_ROOT)
    claim = Claim(
        id="stale-1",
        text="AuthService.login issues a token.",
        kind=ClaimKind.FACT,
        citations=[
            ClaimCitation(revision=STALE_SHA, path="pkg/service.py", start_line=12, end_line=19)
        ],
    )
    vc = verifier.verify_claim(claim)
    assert vc.status is VerificationStatus.UNVERIFIED
    assert VerificationFailureCode.STALE_REVISION in vc.failures
    assert "stale commit" in vc.reason


def test_out_of_bounds_line_range_and_missing_path_are_unverified() -> None:
    _store, _rev_id, verifier = _index_dir(PY_BASIC_ROOT)

    oob_claim = Claim(
        id="oob-1",
        text="Line 999 does something.",
        kind=ClaimKind.FACT,
        citations=[
            ClaimCitation(revision=PINNED_SHA, path="pkg/service.py", start_line=1, end_line=999)
        ],
    )
    vc_oob = verifier.verify_claim(oob_claim)
    assert vc_oob.status is VerificationStatus.UNVERIFIED
    assert VerificationFailureCode.SPAN_OUT_OF_BOUNDS in vc_oob.failures
    assert "exceeds" in vc_oob.reason

    missing_claim = Claim(
        id="missing-1",
        text="Ghost file handles routing.",
        kind=ClaimKind.FACT,
        citations=[
            ClaimCitation(revision=PINNED_SHA, path="pkg/ghost.py", start_line=1, end_line=5)
        ],
    )
    vc_missing = verifier.verify_claim(missing_claim)
    assert vc_missing.status is VerificationStatus.UNVERIFIED
    assert VerificationFailureCode.MISSING_PATH in vc_missing.failures


def test_missing_identifier_produces_partial_status_with_reason() -> None:
    _store, _rev_id, verifier = _index_dir(PY_BASIC_ROOT)
    claim = Claim(
        id="ident-1",
        text="NonExistentHelper validates the payload.",
        kind=ClaimKind.FACT,
        citations=[
            ClaimCitation(revision=PINNED_SHA, path="pkg/service.py", start_line=12, end_line=19)
        ],
        identifiers=["NonExistentHelper"],
    )
    vc = verifier.verify_claim(claim)
    assert vc.status is VerificationStatus.PARTIAL
    assert VerificationFailureCode.MISSING_IDENTIFIER in vc.failures
    assert vc.missing_identifiers == ("NonExistentHelper",)
    assert "NonExistentHelper" in vc.reason


def test_unbacked_call_edge_claim_produces_partial_status_with_reason() -> None:
    _store, _rev_id, verifier = _index_dir(PY_BASIC_ROOT)
    claim = Claim(
        id="edge-1",
        text="AuthService.login calls pkg.utils.add.",
        kind=ClaimKind.FACT,
        citations=[
            ClaimCitation(revision=PINNED_SHA, path="pkg/service.py", start_line=12, end_line=19)
        ],
        identifiers=["AuthService.login"],
        edge_claims=[
            GraphEdgeClaim(
                source="pkg.service.AuthService.login",
                target="pkg.utils.add",
                edge_type="CALLS",
            )
        ],
    )
    vc = verifier.verify_claim(claim)
    assert vc.status is VerificationStatus.PARTIAL
    assert VerificationFailureCode.UNBACKED_EDGE_CLAIM in vc.failures
    assert len(vc.unbacked_edges) == 1
    assert "not backed by dependency graph" in vc.reason


def test_secret_in_cited_excerpt_is_rejected_as_unverified_without_leaking(tmp_path: Path) -> None:
    fake_token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    (tmp_path / "leaky.py").write_text(
        f'def get_key() -> str:\n    return "{fake_token}"\n',
        encoding="utf-8",
    )
    _store, _rev_id, verifier = _index_dir(tmp_path)

    claim = Claim(
        id="sec-1",
        text="get_key returns the hardcoded API token.",
        kind=ClaimKind.FACT,
        citations=[ClaimCitation(revision=PINNED_SHA, path="leaky.py", start_line=1, end_line=2)],
        identifiers=["get_key"],
    )
    vc = verifier.verify_claim(claim)
    assert vc.status is VerificationStatus.UNVERIFIED
    assert VerificationFailureCode.SECRET_IN_EXCERPT in vc.failures
    assert "secret" in vc.reason
    assert vc.citations[0].excerpt is None
    assert fake_token not in vc.reason
