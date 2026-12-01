"""POST /api/revisions/{id}/ask endpoint with verifier, answer cache, and rate limit (step 32)."""

from __future__ import annotations

import os
import re
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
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
from plumbline.graph import RevisionGraph, build_revision_graph
from plumbline.llm import (
    ClaimKind,
    GeminiLLMProvider,
    InvalidModelOutputError,
    LLMProvider,
    LLMProviderError,
)
from plumbline.search import ChunkSpec, HybridConfig, HybridRetriever, LexicalIndex
from plumbline.security.secrets import redact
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


class FileLineResponse(_Schema):
    line_number: int
    text: str
    highlighted: bool


class FileSpanResponse(_Schema):
    revision_id: int
    commit_sha: str
    path: str
    language: str | None
    start_line: int
    end_line: int
    highlight_start: int
    highlight_end: int
    total_lines: int
    source: Literal["snapshot", "chunks"]
    lines: list[FileLineResponse]


_MAX_SPAN_WINDOW_LINES = 240


def _read_revision_file_lines(
    store: Store,
    revision_id: int,
    rel_path: str,
    file_id: int,
    snapshot_root: Path | None,
) -> tuple[list[str], Literal["snapshot", "chunks"]]:
    if snapshot_root is not None:
        resolved_root = snapshot_root.resolve()
        candidate = (resolved_root / rel_path).resolve()
        if candidate.is_relative_to(resolved_root) and candidate.is_file():
            raw = candidate.read_bytes().decode("utf-8", errors="replace")
            return redact(raw).splitlines(), "snapshot"

    chunks = [c for c in store.list_chunks(revision_id) if c.file_id == file_id]
    if not chunks:
        return [], "chunks"
    max_line = max(c.end_line for c in chunks)
    buf = [""] * max_line
    for chunk in chunks:
        chunk_lines = redact(chunk.text).splitlines()
        for offset, text_line in enumerate(chunk_lines):
            idx = chunk.start_line - 1 + offset
            if 0 <= idx < max_line:
                buf[idx] = text_line
    return buf, "chunks"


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


def _default_agent_config() -> InvestigatorConfig:
    raw = os.environ.get("ASK_MAX_TOOL_CALLS", "5").strip()
    try:
        max_calls = max(1, min(8, int(raw)))
    except ValueError:
        max_calls = 5
    return InvestigatorConfig(max_tool_calls=max_calls)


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
    revision_cache: OrderedDict[
        tuple[int, str, str], tuple[list[ChunkSpec], LexicalIndex, RevisionGraph]
    ] = OrderedDict()
    max_cached_revisions = 4

    def _get_revision_assets(
        revision_id: int, commit_sha: str, config_hash: str
    ) -> tuple[list[ChunkSpec], LexicalIndex, RevisionGraph]:
        key = (revision_id, commit_sha, config_hash)
        cached = revision_cache.get(key)
        if cached is not None:
            revision_cache.move_to_end(key)
            return cached
        chunks = _build_chunks_from_store(store, revision_id)
        lex_index = LexicalIndex(store.conn)
        lex_index.index_chunks(revision_id, chunks)
        rev_graph = build_revision_graph(store, revision_id)
        assets = (chunks, lex_index, rev_graph)
        revision_cache[key] = assets
        if len(revision_cache) > max_cached_revisions:
            revision_cache.popitem(last=False)
        return assets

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

        chunks, lex_index, rev_graph = _get_revision_assets(
            revision_id, rev.commit_sha, rev.config_hash
        )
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
        effective_config = agent_config or _default_agent_config()
        agent = InvestigatorAgent(provider, toolbox, store, config=effective_config)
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

    @router.get("/revisions/{revision_id}/files/span", response_model=FileSpanResponse)
    def read_file_span(
        revision_id: int,
        path: Annotated[str, Query(min_length=1, max_length=1024)],
        start_line: Annotated[int, Query(ge=1)] = 1,
        end_line: Annotated[int | None, Query(ge=1)] = None,
        context_lines: Annotated[int, Query(ge=0, le=40)] = 10,
    ) -> FileSpanResponse:
        if path.startswith("/") or "\\" in path or ".." in path.split("/"):
            raise APIError(
                400,
                ErrorCode.BAD_REQUEST,
                "path must be a relative POSIX path without '..' segments.",
            )

        try:
            rev = store.get_revision(revision_id)
        except NotFoundError as exc:
            raise APIError(404, ErrorCode.NOT_FOUND, f"Revision {revision_id} not found.") from exc

        indexed = {f.path: f for f in store.list_files(revision_id) if f.skip_reason is None}
        file_row = indexed.get(path)
        if file_row is None:
            raise APIError(
                404,
                ErrorCode.NOT_FOUND,
                f"Indexed file {path!r} not found in revision {revision_id}.",
            )

        effective_end = start_line if end_line is None else end_line
        if effective_end < start_line:
            raise APIError(
                400,
                ErrorCode.BAD_REQUEST,
                f"end_line ({effective_end}) must be >= start_line ({start_line}).",
            )

        snap_root = snapshot_root_resolver(revision_id) if snapshot_root_resolver else None
        all_lines, source = _read_revision_file_lines(
            store, revision_id, path, file_row.id, snap_root
        )
        total_lines = len(all_lines)
        if total_lines == 0:
            return FileSpanResponse(
                revision_id=rev.id,
                commit_sha=rev.commit_sha,
                path=path,
                language=file_row.language,
                start_line=start_line,
                end_line=effective_end,
                highlight_start=start_line,
                highlight_end=effective_end,
                total_lines=0,
                source=source,
                lines=[],
            )

        window_start = max(1, start_line - context_lines)
        window_end = min(total_lines, effective_end + context_lines)
        if (window_end - window_start + 1) > _MAX_SPAN_WINDOW_LINES:
            window_end = min(total_lines, window_start + _MAX_SPAN_WINDOW_LINES - 1)

        lines_out = [
            FileLineResponse(
                line_number=lineno,
                text=all_lines[lineno - 1],
                highlighted=start_line <= lineno <= effective_end,
            )
            for lineno in range(window_start, window_end + 1)
        ]

        return FileSpanResponse(
            revision_id=rev.id,
            commit_sha=rev.commit_sha,
            path=path,
            language=file_row.language,
            start_line=window_start,
            end_line=window_end,
            highlight_start=start_line,
            highlight_end=min(effective_end, total_lines),
            total_lines=total_lines,
            source=source,
            lines=lines_out,
        )

    return router
