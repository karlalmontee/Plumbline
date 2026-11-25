"""Deterministic claim verifier (spec §5, step 31).

Checks every claim emitted by the investigator against the pinned revision's indexed files,
symbols, structural dependency graph, and secret scanner:
  1. Revision match (rejects stale commit SHAs).
  2. Path exists in the revision's indexed (non-skipped) file set.
  3. Line span is within file bounds and ``1 <= start_line <= end_line``.
  4. Claimed identifiers appear in the cited lines OR the cited span lies inside that symbol.
  5. Graph-edge claims (e.g. ``A CALLS B``) are backed by a structural edge in the graph,
     attaching edge ``origin``, ``resolution_method``, and ``confidence``.
  6. No cited excerpt contains un-redacted secret patterns.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from plumbline.db.models import Symbol, SymbolKind
from plumbline.db.store import Store
from plumbline.graph.builder import RevisionGraph, build_revision_graph
from plumbline.llm.claims import (
    Claim,
    ClaimCitation,
    ClaimKind,
    GraphEdgeClaim,
    StructuredAnswer,
)
from plumbline.security.secrets import find_secrets


class VerificationStatus(StrEnum):
    """UI and API verification badge status from Spec Section 5."""

    VERIFIED = "verified"
    PARTIAL = "partial"
    INFERENCE = "inference"
    UNVERIFIED = "unverified"
    NOT_FOUND = "not_found"


class VerificationFailureCode(StrEnum):
    """Machine-readable reason a verification check failed."""

    STALE_REVISION = "stale_revision"
    MISSING_PATH = "missing_path"
    INVALID_SPAN = "invalid_span"
    SPAN_OUT_OF_BOUNDS = "span_out_of_bounds"
    MISSING_IDENTIFIER = "missing_identifier"
    UNBACKED_EDGE_CLAIM = "unbacked_edge_claim"
    SECRET_IN_EXCERPT = "secret_in_excerpt"  # noqa: S105
    NO_CITATIONS = "no_citations"


@dataclass(frozen=True, slots=True)
class VerifiedEdgeEvidence:
    """Provenance of a structural graph edge backing a claim's edge assertion."""

    source: str
    target: str
    edge_type: str
    origin: str | None
    resolution_method: str | None
    confidence: float


@dataclass(frozen=True, slots=True)
class VerifiedCitation:
    """Verification result for one citation attached to a claim."""

    citation: ClaimCitation
    valid: bool
    failures: tuple[VerificationFailureCode, ...]
    excerpt: str | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class VerifiedClaim:
    """Deterministic verification verdict for one ``Claim``."""

    claim: Claim
    status: VerificationStatus
    reason: str
    failures: tuple[VerificationFailureCode, ...]
    citations: tuple[VerifiedCitation, ...] = ()
    missing_identifiers: tuple[str, ...] = ()
    edge_evidence: tuple[VerifiedEdgeEvidence, ...] = ()
    unbacked_edges: tuple[GraphEdgeClaim, ...] = ()


@dataclass(frozen=True, slots=True)
class VerifiedAnswer:
    """Full verified answer ready for API responses and UI rendering."""

    revision_id: int
    commit_sha: str
    answer_summary: str
    claims: tuple[VerifiedClaim, ...]
    searched: tuple[str, ...]
    status_counts: dict[str, int]


def _symbol_matches_identifier(sym: Symbol, identifier: str) -> bool:
    if sym.qualified_name == identifier or sym.name == identifier:
        return True
    return sym.qualified_name.endswith(f".{identifier}")


def _qname_matches(qname: str, target: str) -> bool:
    return qname == target or qname.endswith(f".{target}")


class ClaimVerifier:
    """Deterministic verifier bound to one indexed revision."""

    def __init__(
        self,
        store: Store,
        revision_id: int,
        *,
        graph: RevisionGraph | None = None,
        snapshot_root: Path | None = None,
    ) -> None:
        self._store = store
        self._revision_id = revision_id
        self._rev = store.get_revision(revision_id)
        self._graph = graph if graph is not None else build_revision_graph(store, revision_id)
        self._snapshot_root = snapshot_root.resolve() if snapshot_root is not None else None

        indexed_files = [f for f in store.list_files(revision_id) if f.skip_reason is None]
        self._files_by_path = {f.path: f for f in indexed_files}
        self._files_by_id = {f.id: f for f in indexed_files}

        self._symbols_by_path: dict[str, list[Symbol]] = {}
        for sym in store.list_symbols(revision_id):
            file_row = self._files_by_id.get(sym.file_id)
            if file_row is not None:
                self._symbols_by_path.setdefault(file_row.path, []).append(sym)

        self._chunks_by_file_id: dict[int, list[Any]] = {}
        for chunk in store.list_chunks(revision_id):
            self._chunks_by_file_id.setdefault(chunk.file_id, []).append(chunk)

        self._lines_cache: dict[str, list[str]] = {}

    @property
    def commit_sha(self) -> str:
        return self._rev.commit_sha

    def _get_file_lines(self, rel_path: str) -> list[str]:
        cached = self._lines_cache.get(rel_path)
        if cached is not None:
            return cached

        lines: list[str] = []
        if self._snapshot_root is not None:
            disk_path = (self._snapshot_root / rel_path).resolve()
            if disk_path.is_relative_to(self._snapshot_root) and disk_path.is_file():
                lines = disk_path.read_bytes().decode("utf-8", errors="replace").splitlines()

        if not lines:
            file_row = self._files_by_path.get(rel_path)
            if file_row is not None:
                chunks = self._chunks_by_file_id.get(file_row.id, [])
                if chunks:
                    max_line = max(int(c.end_line) for c in chunks)
                    buf = [""] * max_line
                    for c in chunks:
                        for offset, line in enumerate(str(c.text).splitlines()):
                            idx = int(c.start_line) - 1 + offset
                            if 0 <= idx < max_line:
                                buf[idx] = line
                    lines = buf
                else:
                    syms = self._symbols_by_path.get(rel_path, [])
                    mod_end = max(
                        (s.end_line for s in syms if s.kind is SymbolKind.MODULE), default=0
                    )
                    lines = [""] * mod_end

        self._lines_cache[rel_path] = lines
        return lines

    def _verify_citation(self, cite: ClaimCitation) -> VerifiedCitation:
        failures: list[VerificationFailureCode] = []
        reasons: list[str] = []

        if cite.revision != self._rev.commit_sha:
            failures.append(VerificationFailureCode.STALE_REVISION)
            reasons.append(
                f"stale commit {cite.revision[:12]} (expected {self._rev.commit_sha[:12]})"
            )

        span_valid = cite.start_line >= 1 and cite.end_line >= cite.start_line
        if not span_valid:
            failures.append(VerificationFailureCode.INVALID_SPAN)
            reasons.append(f"invalid span {cite.start_line}..{cite.end_line}")

        if cite.path not in self._files_by_path:
            failures.append(VerificationFailureCode.MISSING_PATH)
            reasons.append(f"path {cite.path!r} is not in the indexed file set")
            return VerifiedCitation(
                citation=cite,
                valid=False,
                failures=tuple(failures),
                excerpt=None,
                reason="; ".join(reasons),
            )

        lines = self._get_file_lines(cite.path)
        excerpt: str | None = None
        if span_valid:
            if cite.end_line > len(lines):
                failures.append(VerificationFailureCode.SPAN_OUT_OF_BOUNDS)
                reasons.append(
                    f"span {cite.start_line}..{cite.end_line} exceeds {cite.path!r} length "
                    f"({len(lines)} lines)"
                )
            else:
                raw_excerpt = "\n".join(lines[cite.start_line - 1 : cite.end_line])
                secret_hits = find_secrets(raw_excerpt)
                if secret_hits:
                    failures.append(VerificationFailureCode.SECRET_IN_EXCERPT)
                    rules = ", ".join(sorted({f.rule for f in secret_hits}))
                    reasons.append(f"cited excerpt contains un-redacted secret pattern ({rules})")
                else:
                    excerpt = raw_excerpt

        is_valid = len(failures) == 0
        return VerifiedCitation(
            citation=cite,
            valid=is_valid,
            failures=tuple(failures),
            excerpt=excerpt if is_valid else None,
            reason=None if is_valid else "; ".join(reasons),
        )

    def _identifier_supported(
        self,
        identifier: str,
        valid_citations: list[VerifiedCitation],
    ) -> bool:
        short_name = identifier.rsplit(".", 1)[-1]
        for vc in valid_citations:
            if vc.excerpt and (identifier in vc.excerpt or short_name in vc.excerpt):
                return True
            file_syms = self._symbols_by_path.get(vc.citation.path, [])
            for sym in file_syms:
                if _symbol_matches_identifier(sym, identifier) and (
                    sym.start_line <= vc.citation.start_line
                    and vc.citation.end_line <= sym.end_line
                ):
                    return True
        return False

    def _find_edge_evidence(self, edge_claim: GraphEdgeClaim) -> VerifiedEdgeEvidence | None:
        wanted_type = edge_claim.edge_type.strip().upper()
        sg = self._graph.symbol_graph
        best: VerifiedEdgeEvidence | None = None

        for u, v, data in sg.edges(data=True):
            etype = data.get("edge_type")
            if etype is None or etype.value != wanted_type:
                continue
            src_q = str(sg.nodes[u].get("qualified_name", ""))
            dst_q = str(sg.nodes[v].get("qualified_name", ""))
            if not (
                _qname_matches(src_q, edge_claim.source)
                and _qname_matches(dst_q, edge_claim.target)
            ):
                continue
            conf = float(data.get("confidence", 0.0))
            candidate = VerifiedEdgeEvidence(
                source=src_q,
                target=dst_q,
                edge_type=etype.value,
                origin=data["origin"].value if data.get("origin") is not None else None,
                resolution_method=(
                    data["resolution_method"].value
                    if data.get("resolution_method") is not None
                    else None
                ),
                confidence=conf,
            )
            if best is None or candidate.confidence > best.confidence:
                best = candidate
        return best

    def verify_claim(self, claim: Claim) -> VerifiedClaim:
        """Deterministically verify a single ``Claim`` and return its status and reason."""
        if claim.kind is ClaimKind.NOT_FOUND:
            return VerifiedClaim(
                claim=claim,
                status=VerificationStatus.NOT_FOUND,
                reason="Model abstained: evidence not found in the indexed revision.",
                failures=(),
            )

        checked_citations = tuple(self._verify_citation(c) for c in claim.citations)
        hard_failures: list[VerificationFailureCode] = []
        hard_reasons: list[str] = []
        for vc in checked_citations:
            for code in vc.failures:
                if code not in hard_failures:
                    hard_failures.append(code)
            if vc.reason:
                hard_reasons.append(vc.reason)

        if claim.kind is ClaimKind.INFERENCE:
            if hard_failures:
                return VerifiedClaim(
                    claim=claim,
                    status=VerificationStatus.UNVERIFIED,
                    reason="Inference citation check failed: " + "; ".join(hard_reasons),
                    failures=tuple(hard_failures),
                    citations=checked_citations,
                )
            return VerifiedClaim(
                claim=claim,
                status=VerificationStatus.INFERENCE,
                reason="Statically inferred by model from indirect evidence.",
                failures=(),
                citations=checked_citations,
            )

        # FACT claim: requires >= 1 citation and zero hard citation failures
        if not checked_citations:
            return VerifiedClaim(
                claim=claim,
                status=VerificationStatus.UNVERIFIED,
                reason="Fact claim has no citations.",
                failures=(VerificationFailureCode.NO_CITATIONS,),
                citations=(),
            )

        if hard_failures:
            return VerifiedClaim(
                claim=claim,
                status=VerificationStatus.UNVERIFIED,
                reason="; ".join(hard_reasons),
                failures=tuple(hard_failures),
                citations=checked_citations,
            )

        valid_citations = [vc for vc in checked_citations if vc.valid]

        # Check claimed identifiers
        missing_idents = [
            ident
            for ident in claim.identifiers
            if not self._identifier_supported(ident, valid_citations)
        ]

        # Check graph-edge claims
        matched_edges: list[VerifiedEdgeEvidence] = []
        unbacked_edges: list[GraphEdgeClaim] = []
        for ec in claim.edge_claims:
            ev = self._find_edge_evidence(ec)
            if ev is not None:
                matched_edges.append(ev)
            else:
                unbacked_edges.append(ec)

        soft_failures: list[VerificationFailureCode] = []
        soft_reasons: list[str] = []
        if missing_idents:
            soft_failures.append(VerificationFailureCode.MISSING_IDENTIFIER)
            soft_reasons.append(
                f"identifier(s) not confirmed in cited span: {', '.join(missing_idents)}"
            )
        if unbacked_edges:
            soft_failures.append(VerificationFailureCode.UNBACKED_EDGE_CLAIM)
            desc = ", ".join(f"{e.source} -{e.edge_type}-> {e.target}" for e in unbacked_edges)
            soft_reasons.append(f"graph edge claim(s) not backed by dependency graph: {desc}")

        if soft_failures:
            return VerifiedClaim(
                claim=claim,
                status=VerificationStatus.PARTIAL,
                reason="; ".join(soft_reasons),
                failures=tuple(soft_failures),
                citations=checked_citations,
                missing_identifiers=tuple(missing_idents),
                edge_evidence=tuple(matched_edges),
                unbacked_edges=tuple(unbacked_edges),
            )

        return VerifiedClaim(
            claim=claim,
            status=VerificationStatus.VERIFIED,
            reason="All citation, identifier, graph-edge, and secret checks passed.",
            failures=(),
            citations=checked_citations,
            edge_evidence=tuple(matched_edges),
        )

    def verify_answer(self, answer: StructuredAnswer) -> VerifiedAnswer:
        """Verify all claims in a ``StructuredAnswer`` and summarize status counts."""
        verified_claims = tuple(self.verify_claim(c) for c in answer.claims)
        counts: dict[str, int] = {status.value: 0 for status in VerificationStatus}
        for vc in verified_claims:
            counts[vc.status.value] += 1
        return VerifiedAnswer(
            revision_id=self._revision_id,
            commit_sha=self._rev.commit_sha,
            answer_summary=answer.answer_summary,
            claims=verified_claims,
            searched=tuple(answer.searched),
            status_counts=counts,
        )
