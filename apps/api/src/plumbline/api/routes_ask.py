"""POST /api/revisions/{id}/ask endpoint with verifier, answer cache, and rate limit (step 32)."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import Request

from plumbline.agent import (
    InvestigationStatus,
    InvestigatorAgent,
    InvestigatorConfig,
    InvestigatorToolbox,
)
from plumbline.api.errors import APIError, ErrorCode
from plumbline.api.rate_limit import InMemoryRateLimiter
from plumbline.db.store import NotFoundError, Store
from plumbline.graph import build_revision_graph
from plumbline.llm import (
    ClaimKind,
    GeminiLLMProvider,
    InvalidModelOutputError,
    LLMProvider,
    LLMProviderError,
)
from plumbline.search import ChunkSpec, HybridConfig, HybridRetriever, LexicalIndex
from plumbline.verifier import ClaimVerifier, VerificationFailureCode, VerificationStatus

_WS_RE = re.compile(r"\s+")


def normalize_question(question: str) -> str:
    """Normalise question whitespace and case for deterministic answer caching."""
    return _WS_RE.sub(" ", question.strip().lower())


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


class _Schema(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AskRequest(_Schema):
    question: str = Field(min_length=1, max_length=2000)


class VerifiedCitationResponse(_Schema):
    revision: str
    path: str
    start_line: int
    end_line: int
    symbol: str | None
    valid: bool
    failures: list[VerificationFailureCode]
    excerpt: str | None
    reason: str | None


class VerifiedEdgeEvidenceResponse(_Schema):
    source: str
    target: str
    edge_type: str
    origin: str | None
    resolution_method: str | None
    confidence: float


class VerifiedClaimResponse(_Schema):
    id: str
    text: str
    kind: ClaimKind
    status: VerificationStatus
    reason: str
    failures: list[VerificationFailureCode]
    citations: list[VerifiedCitationResponse]
    identifiers: list[str]
    missing_identifiers: list[str]
    edge_evidence: list[VerifiedEdgeEvidenceResponse]


class ToolTraceStepResponse(_Schema):
    step_index: int
    tool_name: str
    arguments: dict[str, Any]
    summary: str
    latency_ms: float
    ok: bool


class AskResponse(_Schema):
    revision_id: int
    commit_sha: str
    question: str
    investigation_id: str
    model: str
    status: InvestigationStatus
    cached: bool
    answer_summary: str
    claims: list[VerifiedClaimResponse]
    searched: list[str]
    status_counts: dict[str, int]
    trace: list[ToolTraceStepResponse]
    tool_calls_used: int
    tokens_used: int
    missing_note: str | None = None


def _build_chunks_from_store(store: Store, revision_id: int) -> list[ChunkSpec]:
    files_by_id = {f.id: f.path for f in store.list_files(revision_id) if f.skip_reason is None}
    syms_by_id = {s.id: s for s in store.list_symbols(revision_id)}
    out: list[ChunkSpec] = []
    for chunk in store.list_chunks(revision_id):
        path = files_by_id.get(chunk.file_id)
        if path is None:
            continue
        sym = syms_by_id.get(chunk.symbol_id) if chunk.symbol_id is not None else None
        out.append(
            ChunkSpec(
                path=path,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                header=chunk.header,
                text=chunk.text,
                chunk_hash=chunk.chunk_hash,
                symbol_name=sym.name if sym is not None else None,
                qualified_name=sym.qualified_name if sym is not None else None,
                symbol_kind=sym.kind if sym is not None else None,
                signature=sym.signature if sym is not None else None,
                docstring=sym.docstring if sym is not None else None,
            )
        )
    return out


def _default_rate_limiter() -> InMemoryRateLimiter:
    max_req = int(os.environ.get("ASK_RATE_LIMIT_MAX", "20"))
    window = float(os.environ.get("ASK_RATE_LIMIT_WINDOW_SECONDS", "60"))
    return InMemoryRateLimiter(max_requests=max_req, window_seconds=window)


def build_ask_router(
    store: Store,
    *,
    llm_provider: LLMProvider | None = None,
    rate_limiter: InMemoryRateLimiter | None = None,
    snapshot_root_resolver: Callable[[int], Path | None] | None = None,
    agent_config: InvestigatorConfig | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["ask"])
    limiter = rate_limiter or _default_rate_limiter()

    @router.post("/revisions/{revision_id}/ask", response_model=AskResponse)
    def ask_revision(revision_id: int, req: AskRequest, request: Request) -> AskResponse:
        allowed, retry_after = limiter.check(_client_ip(request))
        if not allowed:
            raise APIError(
                429,
                ErrorCode.RATE_LIMITED,
                f"Rate limit exceeded for /ask. Retry after {retry_after:.1f}s.",
            )

        try:
            rev = store.get_revision(revision_id)
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, f"Revision {revision_id} not found.") from exc

        provider: LLMProvider
        if llm_provider is not None:
            provider = llm_provider
        else:
            try:
                provider = GeminiLLMProvider()
            except LLMProviderError as exc:
                raise APIError(
                    503,
                    ErrorCode.NOT_READY,
                    "LLM provider is not configured (set GEMINI_API_KEY).",
                ) from exc

        q_norm = normalize_question(req.question)
        cached_payload = store.get_cached_answer(
            rev.commit_sha, q_norm, provider.model_name, rev.config_hash
        )
        if cached_payload is not None:
            cached_payload = {**cached_payload, "cached": True, "question": req.question}
            return AskResponse.model_validate(cached_payload)

        chunks = _build_chunks_from_store(store, revision_id)
        lex_index = LexicalIndex(store.conn)
        lex_index.index_chunks(revision_id, chunks)
        rev_graph = build_revision_graph(store, revision_id)
        retriever = HybridRetriever(
            revision_id=revision_id,
            chunks=chunks,
            lexical_index=lex_index,
            graph=rev_graph,
            store=store,
            config=HybridConfig(enable_vector=False, enable_graph_expansion=True),
        )
        snap_root = snapshot_root_resolver(revision_id) if snapshot_root_resolver else None
        toolbox = InvestigatorToolbox(
            store,
            revision_id,
            retriever=retriever,
            graph=rev_graph,
            snapshot_root=snap_root,
        )
        agent = InvestigatorAgent(provider, toolbox, store, config=agent_config)
        try:
            inv = agent.investigate(req.question)
        except InvalidModelOutputError as exc:
            raise APIError(
                502,
                ErrorCode.INTERNAL_ERROR,
                f"Model returned invalid structured claims JSON: {exc}",
            ) from exc
        except LLMProviderError as exc:
            raise APIError(
                503,
                ErrorCode.NOT_READY,
                f"Upstream LLM provider error: {exc}",
            ) from exc

        verifier = ClaimVerifier(store, revision_id, graph=rev_graph, snapshot_root=snap_root)
        verified = verifier.verify_answer(inv.answer)

        response = AskResponse(
            revision_id=rev.id,
            commit_sha=rev.commit_sha,
            question=req.question,
            investigation_id=inv.investigation_id,
            model=provider.model_name,
            status=inv.status,
            cached=False,
            answer_summary=verified.answer_summary,
            claims=[
                VerifiedClaimResponse(
                    id=vc.claim.id,
                    text=vc.claim.text,
                    kind=vc.claim.kind,
                    status=vc.status,
                    reason=vc.reason,
                    failures=list(vc.failures),
                    citations=[
                        VerifiedCitationResponse(
                            revision=cit.citation.revision,
                            path=cit.citation.path,
                            start_line=cit.citation.start_line,
                            end_line=cit.citation.end_line,
                            symbol=cit.citation.symbol,
                            valid=cit.valid,
                            failures=list(cit.failures),
                            excerpt=cit.excerpt,
                            reason=cit.reason,
                        )
                        for cit in vc.citations
                    ],
                    identifiers=list(vc.claim.identifiers),
                    missing_identifiers=list(vc.missing_identifiers),
                    edge_evidence=[
                        VerifiedEdgeEvidenceResponse(
                            source=ev.source,
                            target=ev.target,
                            edge_type=ev.edge_type,
                            origin=ev.origin,
                            resolution_method=ev.resolution_method,
                            confidence=ev.confidence,
                        )
                        for ev in vc.edge_evidence
                    ],
                )
                for vc in verified.claims
            ],
            searched=list(verified.searched),
            status_counts=verified.status_counts,
            trace=[
                ToolTraceStepResponse(
                    step_index=step.step_index,
                    tool_name=step.tool_name,
                    arguments=step.arguments,
                    summary=step.summary,
                    latency_ms=step.latency_ms,
                    ok=step.ok,
                )
                for step in inv.trace
            ],
            tool_calls_used=inv.tool_calls_used,
            tokens_used=inv.tokens_used,
            missing_note=inv.missing_note,
        )

        if inv.status != "budget_exhausted":
            store.put_cached_answer(
                rev.commit_sha,
                q_norm,
                provider.model_name,
                rev.config_hash,
                response.model_dump(mode="json"),
            )

        return response

    return router
