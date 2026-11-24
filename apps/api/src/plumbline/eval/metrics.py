"""Deterministic retrieval evaluation metrics: Recall@5, Recall@10, and MRR (step 21)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Literal

from plumbline.eval.schema import BenchmarkQuestion

MatchMode = Literal["file", "symbol"]


@dataclass(frozen=True, slots=True)
class RetrievedItem:
    """One ranked retrieval candidate returned by a search configuration."""

    path: str
    symbol: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class QueryEvalResult:
    """Per-question retrieval metrics."""

    question_id: str
    recall_at_5: float
    recall_at_10: float
    reciprocal_rank: float
    first_relevant_rank: int | None
    relevant_count: int
    matched_at_5: int
    matched_at_10: int


@dataclass(frozen=True, slots=True)
class RetrievalMetricsReport:
    """Macro-averaged retrieval metrics across all answerable benchmark questions."""

    query_count: int
    recall_at_5: float
    recall_at_10: float
    mrr: float
    per_query: tuple[QueryEvalResult, ...]


def _dedupe_preserving_order(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def recall_at_k(retrieved: Sequence[str], relevant: AbstractSet[str], k: int) -> float:
    """Compute Recall@k over deduplicated top-k retrieved targets.

    Duplicate entries in ``retrieved`` are collapsed (keeping first rank) so repeated hits for
    the same file or symbol cannot inflate recall or push out distinct candidates.
    """
    if k < 1:
        raise ValueError("k must be >= 1")
    if not relevant:
        return 0.0
    top_k = _dedupe_preserving_order(retrieved)[:k]
    matched = sum(1 for item in top_k if item in relevant)
    return matched / len(relevant)


def recall_at_5(retrieved: Sequence[str], relevant: AbstractSet[str]) -> float:
    """Compute Recall@5."""
    return recall_at_k(retrieved, relevant, 5)


def recall_at_10(retrieved: Sequence[str], relevant: AbstractSet[str]) -> float:
    """Compute Recall@10."""
    return recall_at_k(retrieved, relevant, 10)


def first_relevant_rank(retrieved: Sequence[str], relevant: AbstractSet[str]) -> int | None:
    """Return the 1-based rank of the first relevant item in deduplicated ``retrieved``."""
    if not relevant:
        return None
    for idx, item in enumerate(_dedupe_preserving_order(retrieved), start=1):
        if item in relevant:
            return idx
    return None


def reciprocal_rank(retrieved: Sequence[str], relevant: AbstractSet[str]) -> float:
    """Compute reciprocal rank (1 / rank of first relevant hit, or 0.0 if none)."""
    rank = first_relevant_rank(retrieved, relevant)
    return 0.0 if rank is None else 1.0 / rank


def mean_reciprocal_rank(
    queries: Sequence[tuple[Sequence[str], AbstractSet[str]]],
) -> float:
    """Compute Mean Reciprocal Rank (MRR) across a sequence of ``(retrieved, relevant)`` pairs."""
    if not queries:
        return 0.0
    total = sum(reciprocal_rank(retrieved, relevant) for retrieved, relevant in queries)
    return total / len(queries)


def evaluate_retrieval(
    questions: Sequence[BenchmarkQuestion],
    results_by_question_id: Mapping[str, Sequence[RetrievedItem]],
    *,
    match_by: MatchMode = "file",
) -> RetrievalMetricsReport:
    """Evaluate Recall@5, Recall@10, and MRR over answerable benchmark questions.

    Unanswerable questions (``answerable=False``) are skipped because they have no expected
    ground-truth code targets; abstention is scored separately.
    """
    per_query: list[QueryEvalResult] = []
    for q in questions:
        if not q.answerable:
            continue
        relevant = set(q.expected_files if match_by == "file" else q.expected_symbols)
        if not relevant:
            continue

        raw_items = results_by_question_id.get(q.id, ())
        if match_by == "file":
            ranked = [item.path for item in raw_items if item.path]
        else:
            ranked = [item.symbol for item in raw_items if item.symbol]

        deduped = _dedupe_preserving_order(ranked)
        top5 = deduped[:5]
        top10 = deduped[:10]
        m5 = sum(1 for item in top5 if item in relevant)
        m10 = sum(1 for item in top10 if item in relevant)
        r5 = m5 / len(relevant)
        r10 = m10 / len(relevant)
        rank = first_relevant_rank(deduped, relevant)
        rr = 0.0 if rank is None else 1.0 / rank

        per_query.append(
            QueryEvalResult(
                question_id=q.id,
                recall_at_5=r5,
                recall_at_10=r10,
                reciprocal_rank=rr,
                first_relevant_rank=rank,
                relevant_count=len(relevant),
                matched_at_5=m5,
                matched_at_10=m10,
            )
        )

    n = len(per_query)
    if n == 0:
        return RetrievalMetricsReport(
            query_count=0,
            recall_at_5=0.0,
            recall_at_10=0.0,
            mrr=0.0,
            per_query=(),
        )

    return RetrievalMetricsReport(
        query_count=n,
        recall_at_5=sum(r.recall_at_5 for r in per_query) / n,
        recall_at_10=sum(r.recall_at_10 for r in per_query) / n,
        mrr=sum(r.reciprocal_rank for r in per_query) / n,
        per_query=tuple(per_query),
    )
