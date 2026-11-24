"""Hybrid retriever: symbol lookup, RRF fusion, graph expansion, dedupe, and trace (step 25).

Implements Spec Section 6 deterministically:
  1. Exact and prefix symbol lookup (ahead of fuzzy search).
  2. Reciprocal Rank Fusion (RRF) combining identifier-aware FTS5 BM25 and FAISS vector search.
  3. Structural graph expansion from top hits (callers, callees, imports, base classes) with
     per-hop score decay and a strict depth cap (<= 2).
  4. Overlap deduplication on same-file line spans and strict token-budget enforcement.
  5. Full retrieval trace recording every candidate, score, selection reason, and drop reason.
"""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any, Literal

from plumbline.db.models import EdgeType
from plumbline.db.store import Store
from plumbline.graph.builder import RevisionGraph
from plumbline.search.chunking import ChunkSpec
from plumbline.search.embeddings import EmbeddingAdapter
from plumbline.search.lexical import LexicalIndex
from plumbline.search.vector_index import FaissVectorIndex

SelectionReason = Literal["symbol", "lexical", "semantic", "graph_neighbour", "entry_point"]
DropReason = Literal["overlapping_span", "token_budget", "limit"]

_IDENTIFIER_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_MAX_ALLOWED_GRAPH_DEPTH = 2
_EXPAND_OUT_EDGES: frozenset[EdgeType] = frozenset(
    {EdgeType.CALLS, EdgeType.IMPORTS, EdgeType.EXTENDS, EdgeType.ROUTES_TO}
)
_EXPAND_IN_EDGES: frozenset[EdgeType] = frozenset({EdgeType.CALLS, EdgeType.ROUTES_TO})


def estimate_tokens(text: str) -> int:
    """Deterministic lightweight token estimate (~4 chars per token, minimum 1)."""
    return max(1, (len(text) + 3) // 4)


@dataclass(frozen=True, slots=True)
class HybridConfig:
    """Tunable parameters for ``HybridRetriever``."""

    rrf_k: int = 60
    lexical_weight: float = 1.0
    vector_weight: float = 1.0
    symbol_exact_qname_boost: float = 0.08
    symbol_exact_name_boost: float = 0.06
    symbol_prefix_boost: float = 0.025
    entry_point_boost: float = 0.005
    enable_symbol_lookup: bool = True
    enable_lexical: bool = True
    enable_vector: bool = True
    enable_graph_expansion: bool = True
    graph_depth: int = 1
    graph_seed_top_k: int = 3
    graph_decay: float = 0.5
    graph_max_neighbours: int = 10
    candidate_pool: int = 25
    token_budget: int = 2000
    limit: int = 10


@dataclass(frozen=True, slots=True)
class RetrievalCandidate:
    """One ranked retrieval candidate with provenance and selection/drop status."""

    chunk_key: str
    path: str
    qualified_name: str | None
    start_line: int
    end_line: int
    text: str
    token_estimate: int
    score: float
    reasons: tuple[SelectionReason, ...]
    reason_detail: str
    selected: bool
    dropped_reason: DropReason | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_key": self.chunk_key,
            "path": self.path,
            "qualified_name": self.qualified_name,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "token_estimate": self.token_estimate,
            "score": round(self.score, 6),
            "reasons": list(self.reasons),
            "reason_detail": self.reason_detail,
            "selected": self.selected,
            "dropped_reason": self.dropped_reason,
        }


@dataclass(frozen=True, slots=True)
class RetrievalTrace:
    """Full audit trace of a retrieval invocation (stored in SQLite when a Store is provided)."""

    query: str
    revision_id: int
    token_budget: int
    tokens_used: int
    max_graph_depth: int
    total_candidates: int
    selected_count: int
    candidates: tuple[RetrievalCandidate, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "revision_id": self.revision_id,
            "token_budget": self.token_budget,
            "tokens_used": self.tokens_used,
            "max_graph_depth": self.max_graph_depth,
            "total_candidates": self.total_candidates,
            "selected_count": self.selected_count,
            "candidates": [c.to_dict() for c in self.candidates],
        }


@dataclass(frozen=True, slots=True)
class HybridRetrievalResult:
    """Selected retrieval hits paired with the full retrieval trace."""

    hits: tuple[RetrievalCandidate, ...]
    trace: RetrievalTrace
    trace_id: int | None = None


@dataclass
class _Accumulator:
    chunk_key: str
    chunk: ChunkSpec
    score: float = 0.0
    reasons: list[SelectionReason] | None = None
    details: list[str] | None = None

    def add(self, delta: float, reason: SelectionReason, detail: str) -> None:
        self.score += delta
        if self.reasons is None:
            self.reasons = []
        if reason not in self.reasons:
            self.reasons.append(reason)
        if self.details is None:
            self.details = []
        self.details.append(detail)


def _spans_overlap(start_a: int, end_a: int, start_b: int, end_b: int) -> bool:
    return start_a <= end_b and start_b <= end_a


class HybridRetriever:
    """Combines symbol lookup, FTS5 BM25, FAISS vector search, and structural graph expansion."""

    def __init__(
        self,
        revision_id: int,
        chunks: Sequence[ChunkSpec],
        *,
        lexical_index: LexicalIndex | None = None,
        vector_index: FaissVectorIndex | None = None,
        embedder: EmbeddingAdapter | None = None,
        graph: RevisionGraph | None = None,
        entry_point_qnames: AbstractSet[str] = frozenset(),
        store: Store | None = None,
        config: HybridConfig | None = None,
    ) -> None:
        self._revision_id = revision_id
        self._lexical = lexical_index
        self._vector = vector_index
        self._embedder = embedder
        self._graph = graph
        self._entry_points = frozenset(entry_point_qnames)
        self._store = store
        self._cfg = config or HybridConfig()

        self._chunks_by_key: dict[str, ChunkSpec] = {}
        self._keys_by_qname: dict[str, list[str]] = {}
        self._keys_by_path: dict[str, list[str]] = {}

        for idx, chunk in enumerate(chunks):
            key = f"{chunk.path}:{chunk.start_line}-{chunk.end_line}:{idx}"
            self._chunks_by_key[key] = chunk
            self._keys_by_path.setdefault(chunk.path, []).append(key)
            if chunk.qualified_name:
                self._keys_by_qname.setdefault(chunk.qualified_name, []).append(key)

    def _get_or_create(
        self,
        pool: dict[str, _Accumulator],
        chunk_key: str,
    ) -> _Accumulator | None:
        chunk = self._chunks_by_key.get(chunk_key)
        if chunk is None:
            return None
        acc = pool.get(chunk_key)
        if acc is None:
            acc = _Accumulator(chunk_key=chunk_key, chunk=chunk)
            pool[chunk_key] = acc
        return acc

    def _run_symbol_lookup(self, query: str, pool: dict[str, _Accumulator]) -> None:
        raw_q = query.strip().lower()
        if not raw_q:
            return
        query_terms = list(
            dict.fromkeys(
                [
                    raw_q,
                    *(m.group(0).lower().strip(".") for m in _IDENTIFIER_TOKEN_RE.finditer(query)),
                ]
            )
        )
        query_terms = [t for t in query_terms if len(t) >= 2]
        if not query_terms:
            return

        for key, chunk in self._chunks_by_key.items():
            qname_l = chunk.qualified_name.lower() if chunk.qualified_name else ""
            sname_l = chunk.symbol_name.lower() if chunk.symbol_name else ""
            if not qname_l and not sname_l:
                continue

            best_boost = 0.0
            best_detail = ""
            for term in query_terms:
                if qname_l and (qname_l == term or qname_l.endswith(f".{term}")):
                    if self._cfg.symbol_exact_qname_boost > best_boost:
                        best_boost = self._cfg.symbol_exact_qname_boost
                        best_detail = f"exact qualified_name match ({term})"
                elif sname_l and sname_l == term:
                    if self._cfg.symbol_exact_name_boost > best_boost:
                        best_boost = self._cfg.symbol_exact_name_boost
                        best_detail = f"exact symbol_name match ({term})"
                elif (
                    len(term) >= 3
                    and (
                        (sname_l and sname_l.startswith(term))
                        or (qname_l and qname_l.startswith(term))
                    )
                    and self._cfg.symbol_prefix_boost > best_boost
                ):
                    best_boost = self._cfg.symbol_prefix_boost
                    best_detail = f"prefix symbol match ({term})"

            if best_boost > 0.0:
                acc = self._get_or_create(pool, key)
                if acc is not None:
                    acc.add(best_boost, "symbol", best_detail)

    def _run_lexical(self, query: str, pool: dict[str, _Accumulator]) -> None:
        if self._lexical is None:
            return
        hits = self._lexical.search(self._revision_id, query, limit=self._cfg.candidate_pool)
        for rank, hit in enumerate(hits, start=1):
            acc = self._get_or_create(pool, hit.chunk_key)
            if acc is None:
                continue
            rrf_delta = self._cfg.lexical_weight / (self._cfg.rrf_k + rank)
            acc.add(rrf_delta, "lexical", f"lexical BM25 rank #{rank}")

    def _run_vector(self, query: str, pool: dict[str, _Accumulator]) -> None:
        if self._vector is None or self._embedder is None:
            return
        hits = self._vector.search(query, self._embedder, limit=self._cfg.candidate_pool)
        for rank, hit in enumerate(hits, start=1):
            acc = self._get_or_create(pool, hit.chunk_key)
            if acc is None:
                continue
            rrf_delta = self._cfg.vector_weight / (self._cfg.rrf_k + rank)
            acc.add(rrf_delta, "semantic", f"vector cosine rank #{rank} (sim={hit.score:.3f})")

    def _run_graph_expansion(self, pool: dict[str, _Accumulator]) -> None:
        if self._graph is None or self._cfg.graph_depth <= 0 or not pool:
            return

        max_depth = min(self._cfg.graph_depth, _MAX_ALLOWED_GRAPH_DEPTH)
        seeds = sorted(
            pool.values(),
            key=lambda a: (-a.score, a.chunk.path, a.chunk.start_line),
        )[: self._cfg.graph_seed_top_k]

        sg = self._graph.symbol_graph
        added_neighbours = 0

        for seed in seeds:
            if not seed.chunk.qualified_name:
                continue
            seed_ids = self._graph.symbol_ids_for(seed.chunk.qualified_name)
            if not seed_ids:
                continue

            visited: set[int] = set(seed_ids)
            queue: deque[tuple[int, int]] = deque((sid, 0) for sid in seed_ids)

            while queue and added_neighbours < self._cfg.graph_max_neighbours:
                cur_id, depth = queue.popleft()
                if depth >= max_depth:
                    continue
                next_depth = depth + 1

                # Outgoing edges: callees (CALLS/ROUTES_TO), imports (IMPORTS), bases (EXTENDS)
                neighbours: list[tuple[int, str, EdgeType]] = []
                for _u, v, data in sg.out_edges(cur_id, data=True):
                    etype = data.get("edge_type")
                    if etype in _EXPAND_OUT_EDGES:
                        role = {
                            EdgeType.CALLS: "callee",
                            EdgeType.ROUTES_TO: "route_target",
                            EdgeType.IMPORTS: "import",
                            EdgeType.EXTENDS: "base_class",
                        }.get(etype, "out")
                        neighbours.append((v, role, etype))

                # Incoming edges: callers (CALLS/ROUTES_TO)
                for u, _v, data in sg.in_edges(cur_id, data=True):
                    etype = data.get("edge_type")
                    if etype in _EXPAND_IN_EDGES:
                        neighbours.append((u, "caller", etype))

                for nbr_id, role, etype in neighbours:
                    if nbr_id in visited:
                        continue
                    visited.add(nbr_id)
                    queue.append((nbr_id, next_depth))

                    node_data = sg.nodes.get(nbr_id, {})
                    nbr_qname = node_data.get("qualified_name")
                    nbr_path = node_data.get("file_path")

                    target_keys: list[str] = []
                    if isinstance(nbr_qname, str) and nbr_qname in self._keys_by_qname:
                        target_keys = self._keys_by_qname[nbr_qname]
                    elif isinstance(nbr_path, str) and nbr_path in self._keys_by_path:
                        target_keys = self._keys_by_path[nbr_path][:1]

                    decayed = seed.score * (self._cfg.graph_decay**next_depth)
                    for tkey in target_keys:
                        acc = self._get_or_create(pool, tkey)
                        if acc is None:
                            continue
                        acc.add(
                            decayed,
                            "graph_neighbour",
                            f"{role} via {etype.value} (depth={next_depth} from "
                            f"{seed.chunk.qualified_name})",
                        )
                        added_neighbours += 1
                        if added_neighbours >= self._cfg.graph_max_neighbours:
                            break

    def retrieve(
        self,
        query: str,
        *,
        persist_trace: bool = True,
    ) -> HybridRetrievalResult:
        """Execute hybrid retrieval, deduplicate spans, enforce token budget, and record trace."""
        pool: dict[str, _Accumulator] = {}

        if self._cfg.enable_symbol_lookup:
            self._run_symbol_lookup(query, pool)
        if self._cfg.enable_lexical:
            self._run_lexical(query, pool)
        if self._cfg.enable_vector:
            self._run_vector(query, pool)

        # Entry-point prior boost when a candidate is a known entry point
        if self._entry_points:
            for acc in pool.values():
                if acc.chunk.qualified_name in self._entry_points:
                    acc.add(self._cfg.entry_point_boost, "entry_point", "entry point seed")

        if self._cfg.enable_graph_expansion:
            self._run_graph_expansion(pool)

        ranked = sorted(
            pool.values(),
            key=lambda a: (
                -a.score,
                a.chunk.path,
                a.chunk.start_line,
                a.chunk.qualified_name or "",
            ),
        )

        selected_spans_by_path: dict[str, list[tuple[int, int]]] = {}
        selected_hits: list[RetrievalCandidate] = []
        all_candidates: list[RetrievalCandidate] = []
        tokens_used = 0

        for acc in ranked:
            c = acc.chunk
            tok_est = estimate_tokens(c.contextual_text)
            reasons = tuple(acc.reasons or ())
            detail = "; ".join(acc.details or ())

            drop_reason: DropReason | None = None
            existing_spans = selected_spans_by_path.get(c.path, [])
            if any(_spans_overlap(c.start_line, c.end_line, s, e) for s, e in existing_spans):
                drop_reason = "overlapping_span"
            elif len(selected_hits) >= self._cfg.limit:
                drop_reason = "limit"
            elif tokens_used + tok_est > self._cfg.token_budget:
                drop_reason = "token_budget"

            is_selected = drop_reason is None
            cand = RetrievalCandidate(
                chunk_key=acc.chunk_key,
                path=c.path,
                qualified_name=c.qualified_name,
                start_line=c.start_line,
                end_line=c.end_line,
                text=c.contextual_text,
                token_estimate=tok_est,
                score=round(acc.score, 6),
                reasons=reasons,
                reason_detail=detail,
                selected=is_selected,
                dropped_reason=drop_reason,
            )
            all_candidates.append(cand)
            if is_selected:
                selected_hits.append(cand)
                selected_spans_by_path.setdefault(c.path, []).append((c.start_line, c.end_line))
                tokens_used += tok_est

        trace = RetrievalTrace(
            query=query,
            revision_id=self._revision_id,
            token_budget=self._cfg.token_budget,
            tokens_used=tokens_used,
            max_graph_depth=min(self._cfg.graph_depth, _MAX_ALLOWED_GRAPH_DEPTH)
            if self._cfg.enable_graph_expansion
            else 0,
            total_candidates=len(all_candidates),
            selected_count=len(selected_hits),
            candidates=tuple(all_candidates),
        )

        trace_id: int | None = None
        if persist_trace and self._store is not None:
            trace_id = self._store.save_retrieval_trace(
                self._revision_id,
                query,
                trace.to_dict(),
            )

        return HybridRetrievalResult(
            hits=tuple(selected_hits),
            trace=trace,
            trace_id=trace_id,
        )
