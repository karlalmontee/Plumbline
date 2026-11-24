"""Unit tests for retrieval metrics (Recall@5, Recall@10, MRR) and citation checker (step 21)."""

from __future__ import annotations

import pytest

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    FileIn,
    RepositoryIn,
    RevisionIn,
    SymbolIn,
    SymbolKind,
)
from plumbline.db.store import Store
from plumbline.eval import (
    BenchmarkQuestion,
    CitationCandidate,
    CitationCheckFailure,
    CitationSpan,
    IndexedFileIndex,
    RetrievedItem,
    check_citation,
    check_citations,
    evaluate_retrieval,
    first_relevant_rank,
    mean_reciprocal_rank,
    recall_at_5,
    recall_at_10,
    recall_at_k,
    reciprocal_rank,
)

# ===================================================================== retrieval metrics


def test_recall_at_5_and_10_hand_computed() -> None:
    relevant = {"a.py", "b.py", "c.py"}
    # Rank 1: a.py (hit), Rank 2..5: noise, Rank 6: b.py (hit), Rank 11: c.py (outside top 10)
    retrieved = [
        "a.py",
        "x1.py",
        "x2.py",
        "x3.py",
        "x4.py",
        "b.py",
        "x5.py",
        "x6.py",
        "x7.py",
        "x8.py",
        "c.py",
    ]
    # Top 5 has 1 of 3 relevant -> 1/3
    assert recall_at_5(retrieved, relevant) == pytest.approx(1 / 3)
    # Top 10 has 2 of 3 relevant -> 2/3
    assert recall_at_10(retrieved, relevant) == pytest.approx(2 / 3)
    # Top 11 has all 3 of 3 -> 1.0
    assert recall_at_k(retrieved, relevant, 11) == pytest.approx(1.0)


def test_recall_deduplicates_repeated_hits_preserving_rank() -> None:
    relevant = {"a.py", "b.py"}
    # Repeated "a.py" chunks must not count twice or push "b.py" out of top-5
    retrieved = ["a.py", "a.py", "a.py", "x1.py", "x2.py", "x3.py", "b.py"]
    # Deduplicated list: ["a.py", "x1.py", "x2.py", "x3.py", "b.py"] -> both in top 5!
    assert recall_at_5(retrieved, relevant) == pytest.approx(1.0)
    assert recall_at_10(retrieved, relevant) == pytest.approx(1.0)


def test_recall_edge_cases() -> None:
    assert recall_at_5([], {"a.py"}) == 0.0
    assert recall_at_5(["a.py"], set()) == 0.0
    with pytest.raises(ValueError, match="k must be >= 1"):
        recall_at_k(["a.py"], {"a.py"}, 0)


def test_mrr_and_reciprocal_rank_hand_computed() -> None:
    # Q1: first hit at rank 1 -> RR = 1.0
    # Q2: first hit at rank 2 -> RR = 0.5
    # Q3: first hit at rank 4 -> RR = 0.25
    # Q4: no hit             -> RR = 0.0
    # Mean = (1.0 + 0.5 + 0.25 + 0.0) / 4 = 1.75 / 4 = 0.4375
    queries: list[tuple[list[str], set[str]]] = [
        (["a.py", "b.py"], {"a.py"}),
        (["x.py", "b.py", "c.py"], {"b.py", "c.py"}),
        (["x1.py", "x2.py", "x3.py", "d.py"], {"d.py"}),
        (["x1.py", "x2.py"], {"missing.py"}),
    ]
    assert first_relevant_rank(queries[0][0], queries[0][1]) == 1
    assert first_relevant_rank(queries[1][0], queries[1][1]) == 2
    assert first_relevant_rank(queries[2][0], queries[2][1]) == 4
    assert first_relevant_rank(queries[3][0], queries[3][1]) is None

    assert reciprocal_rank(*queries[0]) == pytest.approx(1.0)
    assert reciprocal_rank(*queries[1]) == pytest.approx(0.5)
    assert reciprocal_rank(*queries[2]) == pytest.approx(0.25)
    assert reciprocal_rank(*queries[3]) == pytest.approx(0.0)
    assert mean_reciprocal_rank(queries) == pytest.approx(0.4375)
    assert mean_reciprocal_rank([]) == 0.0


def test_evaluate_retrieval_over_synthetic_questions_file_and_symbol_modes() -> None:
    questions = [
        BenchmarkQuestion(
            id="q1",
            question="Where is alpha?",
            split="dev",
            answerable=True,
            expected_files=["pkg/a.py", "pkg/b.py"],
            expected_symbols=["pkg.a.alpha", "pkg.b.beta"],
            required_citation_spans=[
                CitationSpan(path="pkg/a.py", start_line=1, end_line=10, needs_review=False)
            ],
        ),
        BenchmarkQuestion(
            id="q2",
            question="Where is gamma?",
            split="dev",
            answerable=True,
            expected_files=["pkg/c.py"],
            expected_symbols=["pkg.c.gamma"],
            required_citation_spans=[
                CitationSpan(path="pkg/c.py", start_line=1, end_line=10, needs_review=False)
            ],
        ),
        BenchmarkQuestion(
            id="q3-unanswerable",
            question="Where is non-existent feature?",
            split="dev",
            answerable=False,
        ),
    ]

    results = {
        "q1": [
            RetrievedItem(path="pkg/x.py", symbol="pkg.x.noise", score=0.9),
            RetrievedItem(path="pkg/a.py", symbol="pkg.a.alpha", score=0.8),
            RetrievedItem(path="pkg/x2.py", symbol="pkg.x2.noise", score=0.7),
            RetrievedItem(path="pkg/x3.py", symbol="pkg.x3.noise", score=0.6),
            RetrievedItem(path="pkg/x4.py", symbol="pkg.x4.noise", score=0.5),
            RetrievedItem(path="pkg/b.py", symbol="pkg.b.beta", score=0.4),
        ],
        "q2": [
            RetrievedItem(path="pkg/c.py", symbol="pkg.c.gamma", score=0.95),
        ],
    }

    # File mode:
    # q1: Recall@5 = 1/2 = 0.5, Recall@10 = 2/2 = 1.0, RR = 1/2 = 0.5
    # q2: Recall@5 = 1/1 = 1.0, Recall@10 = 1/1 = 1.0, RR = 1/1 = 1.0
    # q3: skipped (unanswerable)
    # Macro averages: R@5 = 0.75, R@10 = 1.0, MRR = 0.75
    file_report = evaluate_retrieval(questions, results, match_by="file")
    assert file_report.query_count == 2
    assert file_report.recall_at_5 == pytest.approx(0.75)
    assert file_report.recall_at_10 == pytest.approx(1.0)
    assert file_report.mrr == pytest.approx(0.75)

    # Symbol mode produces identical hand-computed numbers on this synthetic set
    sym_report = evaluate_retrieval(questions, results, match_by="symbol")
    assert sym_report.query_count == 2
    assert sym_report.recall_at_5 == pytest.approx(0.75)
    assert sym_report.recall_at_10 == pytest.approx(1.0)
    assert sym_report.mrr == pytest.approx(0.75)


# ===================================================================== citation checker


def test_citation_checker_valid_and_all_failure_modes() -> None:
    pinned_sha = "a" * 40
    stale_sha = "b" * 40
    index = IndexedFileIndex(
        commit_sha=pinned_sha,
        file_line_counts={"src/app.py": 120, "src/util.py": 45},
    )

    valid_cite = CitationCandidate(
        revision=pinned_sha, path="src/app.py", start_line=10, end_line=120
    )
    res_ok = check_citation(valid_cite, index)
    assert res_ok.valid is True
    assert res_ok.failures == ()
    assert res_ok.reason is None

    # Stale revision
    stale_cite = CitationCandidate(revision=stale_sha, path="src/app.py", start_line=1, end_line=10)
    res_stale = check_citation(stale_cite, index)
    assert res_stale.valid is False
    assert res_stale.failures == (CitationCheckFailure.STALE_REVISION,)

    # Missing path
    missing_cite = CitationCandidate(
        revision=pinned_sha, path="src/ghost.py", start_line=1, end_line=5
    )
    res_missing = check_citation(missing_cite, index)
    assert res_missing.valid is False
    assert res_missing.failures == (CitationCheckFailure.MISSING_PATH,)

    # Invalid span (end < start)
    inv_cite = CitationCandidate(revision=pinned_sha, path="src/app.py", start_line=30, end_line=20)
    res_inv = check_citation(inv_cite, index)
    assert res_inv.valid is False
    assert res_inv.failures == (CitationCheckFailure.INVALID_SPAN,)

    # Out-of-bounds span (end_line > file length 45)
    oob_cite = CitationCandidate(
        revision=pinned_sha, path="src/util.py", start_line=40, end_line=46
    )
    res_oob = check_citation(oob_cite, index)
    assert res_oob.valid is False
    assert res_oob.failures == (CitationCheckFailure.SPAN_OUT_OF_BOUNDS,)

    # Multiple simultaneous failures reported together
    multi_bad = CitationCandidate(revision=stale_sha, path="src/nope.py", start_line=0, end_line=-1)
    res_multi = check_citation(multi_bad, index)
    assert res_multi.valid is False
    assert set(res_multi.failures) == {
        CitationCheckFailure.STALE_REVISION,
        CitationCheckFailure.INVALID_SPAN,
        CitationCheckFailure.MISSING_PATH,
    }

    # Batch validity rate: 2 valid out of 5 -> 0.4
    batch = check_citations([valid_cite, valid_cite, stale_cite, missing_cite, oob_cite], index)
    assert batch.total == 5
    assert batch.valid_count == 2
    assert batch.invalid_count == 3
    assert batch.validity_rate == pytest.approx(0.4)


def test_indexed_file_index_from_store_excludes_skipped_files() -> None:
    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    sha = "c" * 40
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/cite", display_name="owner/cite")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha=sha,
            parser_version="0.4.0",
            config_hash="cfg-cite",
        )
    )
    indexed_file = store.add_file(
        FileIn(revision_id=rev.id, path="pkg/mod.py", language="python", size_bytes=100)
    )
    store.add_file(
        FileIn(
            revision_id=rev.id,
            path=".env",
            language=None,
            size_bytes=50,
            skip_reason="secret_file",
        )
    )
    store.add_symbol(
        SymbolIn(
            file_id=indexed_file.id,
            name="mod",
            qualified_name="pkg.mod",
            kind=SymbolKind.MODULE,
            start_line=1,
            end_line=35,
        )
    )

    index = IndexedFileIndex.from_store(store, rev.id)
    assert index.commit_sha == sha
    assert check_citation(
        CitationCandidate(revision=sha, path="pkg/mod.py", start_line=1, end_line=35),
        index,
    ).valid
    assert check_citation(
        CitationCandidate(revision=sha, path="pkg/mod.py", start_line=1, end_line=36),
        index,
    ).failures == (CitationCheckFailure.SPAN_OUT_OF_BOUNDS,)
    assert check_citation(
        CitationCandidate(revision=sha, path=".env", start_line=1, end_line=1),
        index,
    ).failures == (CitationCheckFailure.MISSING_PATH,)
