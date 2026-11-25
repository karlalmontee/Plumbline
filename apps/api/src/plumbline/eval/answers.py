"""Answer-quality evaluation harness over benchmark splits (step 33).

Runs the full ``InvestigatorAgent`` -> ``ClaimVerifier`` pipeline over a benchmark split
(default: ``test``), computes citation precision, verified-claim rate, unsupported-claim rate,
and abstention accuracy on unanswerable questions, writes ``eval/results/answers.json``, and
generates a human-rubric review sheet with explicit sample size and ``not_reviewed`` status.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from plumbline.agent import (
    InvestigatorAgent,
    InvestigatorConfig,
    InvestigatorToolbox,
    ToolTraceStep,
)
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn
from plumbline.db.store import Store
from plumbline.eval.runner import ensure_dataset_checkout
from plumbline.eval.schema import (
    BenchmarkDataset,
    BenchmarkQuestion,
    EvalSplit,
    load_benchmark_dataset,
)
from plumbline.graph import build_revision_graph
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.llm.claims import (
    Claim,
    ClaimCitation,
    ClaimKind,
    InvalidModelOutputError,
    StructuredAnswer,
)
from plumbline.llm.provider import (
    DEFAULT_GEMINI_MODEL,
    GeminiLLMProvider,
    LLMProvider,
    LLMProviderError,
    LLMResponse,
    Message,
    MockLLMProvider,
    ToolCallRequest,
    ToolDefinition,
)
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.search import ChunkSpec, HybridConfig, HybridRetriever, LexicalIndex
from plumbline.verifier import ClaimVerifier, VerificationStatus, VerifiedAnswer

ProviderMode = Literal["auto", "gemini", "mock"]

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
_SNAKE_OR_CAMEL_RE = re.compile(r"\b(?:[a-z]+_[a-z0-9_]+|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b")
_STOPWORDS = frozenset(
    {
        "how",
        "does",
        "where",
        "what",
        "which",
        "when",
        "why",
        "into",
        "from",
        "with",
        "that",
        "this",
        "have",
        "find",
        "build",
        "built",
        "flask",
        "module",
        "return",
        "value",
        "object",
        "internal",
        "implemented",
    }
)


@dataclass(frozen=True, slots=True)
class QuestionAnswerEval:
    """Measured outcome of running the investigator + verifier on one benchmark question."""

    question_id: str
    question: str
    split: EvalSplit
    answerable: bool
    category: str | None
    investigation_status: str
    abstained: bool
    answer_summary: str
    tool_calls_used: int
    tokens_used: int
    latency_ms: float
    total_citations: int
    valid_citations: int
    total_claims: int
    verified_claims: int
    partial_claims: int
    inference_claims: int
    unverified_claims: int
    not_found_claims: int
    expected_file_hit: bool | None
    claims_detail: tuple[dict[str, Any], ...]
    trace_detail: tuple[dict[str, Any], ...]
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "question": self.question,
            "split": self.split,
            "answerable": self.answerable,
            "category": self.category,
            "investigation_status": self.investigation_status,
            "abstained": self.abstained,
            "answer_summary": self.answer_summary,
            "tool_calls_used": self.tool_calls_used,
            "tokens_used": self.tokens_used,
            "latency_ms": round(self.latency_ms, 2),
            "total_citations": self.total_citations,
            "valid_citations": self.valid_citations,
            "total_claims": self.total_claims,
            "verified_claims": self.verified_claims,
            "partial_claims": self.partial_claims,
            "inference_claims": self.inference_claims,
            "unverified_claims": self.unverified_claims,
            "not_found_claims": self.not_found_claims,
            "expected_file_hit": self.expected_file_hit,
            "claims": list(self.claims_detail),
            "trace": list(self.trace_detail),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class AnswerQualityReport:
    """Aggregate answer-quality metrics across a benchmark split."""

    repo_name: str
    canonical_url: str
    commit_sha: str
    split: EvalSplit
    provider_name: str
    provider_mode: Literal["real", "mock"]
    model_name: str
    question_count: int
    answerable_count: int
    unanswerable_count: int
    citation_precision: float
    verified_claim_rate: float
    unsupported_claim_rate: float
    unverified_claim_rate: float
    abstention_accuracy: float
    false_abstention_rate: float
    total_citations: int
    valid_citations: int
    total_claims: int
    non_abstention_claims: int
    verified_claims: int
    partial_claims: int
    inference_claims: int
    unverified_claims: int
    not_found_claims: int
    unanswerable_abstained: int
    answerable_abstained: int
    error_count: int
    human_review_status: Literal["not_reviewed", "in_progress", "reviewed"]
    rubric_sample_size: int
    per_question: tuple[QuestionAnswerEval, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo_name": self.repo_name,
            "canonical_url": self.canonical_url,
            "commit_sha": self.commit_sha,
            "split": self.split,
            "provider_name": self.provider_name,
            "provider_mode": self.provider_mode,
            "is_mock_baseline": self.provider_mode == "mock",
            "model_name": self.model_name,
            "human_review_status": self.human_review_status,
            "rubric_sample_size": self.rubric_sample_size,
            "sample_counts": {
                "total_questions": self.question_count,
                "answerable": self.answerable_count,
                "unanswerable": self.unanswerable_count,
                "errors": self.error_count,
            },
            "metrics": {
                "citation_precision": round(self.citation_precision, 4),
                "verified_claim_rate": round(self.verified_claim_rate, 4),
                "unsupported_claim_rate": round(self.unsupported_claim_rate, 4),
                "unverified_claim_rate": round(self.unverified_claim_rate, 4),
                "abstention_accuracy": round(self.abstention_accuracy, 4),
                "false_abstention_rate": round(self.false_abstention_rate, 4),
            },
            "counts": {
                "total_citations": self.total_citations,
                "valid_citations": self.valid_citations,
                "total_claims": self.total_claims,
                "non_abstention_claims": self.non_abstention_claims,
                "verified_claims": self.verified_claims,
                "partial_claims": self.partial_claims,
                "inference_claims": self.inference_claims,
                "unverified_claims": self.unverified_claims,
                "not_found_claims": self.not_found_claims,
                "unanswerable_abstained": self.unanswerable_abstained,
                "answerable_abstained": self.answerable_abstained,
            },
            "per_question": [q.to_dict() for q in self.per_question],
        }


def _extract_search_query(question: str) -> str:
    """Pick the most specific symbol or keyword from ``question`` for the offline mock."""
    dotted: list[str] = _IDENT_RE.findall(question)
    if dotted:
        return str(dotted[0]).rsplit(".", 1)[-1]
    snake_or_camel: list[str] = _SNAKE_OR_CAMEL_RE.findall(question)
    if snake_or_camel:
        return str(snake_or_camel[0])
    words = [
        str(w)
        for w in re.findall(r"[A-Za-z][A-Za-z0-9_]{3,}", question)
        if str(w).lower() not in _STOPWORDS
    ]
    return words[0] if words else question[:40]


def _unwrap_tool_json(wrapped: str) -> dict[str, Any]:
    """Parse JSON inside ``<untrusted_repo_data>...</untrusted_repo_data>``."""
    start = wrapped.find("{")
    end = wrapped.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {}
    try:
        parsed = json.loads(wrapped[start : end + 1])
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def build_offline_mock_provider(commit_sha: str) -> MockLLMProvider:
    """Create a deterministic tool-using mock provider that exercises the real toolbox + verifier.

    Unlike a canned string responder, this mock issues real ``search_symbol`` and ``read_span``
    tool calls against the indexed revision and constructs claims strictly from the returned tool
    outputs (or abstains with ``not_found`` when ``search_symbol`` finds no matching symbols).
    """

    def _handler(
        messages: Sequence[Message],
        tools: Sequence[ToolDefinition],
        json_mode: bool,
    ) -> LLMResponse:
        del tools, json_mode
        user_question = next((m.content for m in messages if m.role == "user"), "")
        tool_msgs = [m for m in messages if m.role == "tool"]

        # Turn 1: search for the primary identifier / concept from the question.
        if not tool_msgs:
            query = _extract_search_query(user_question)
            return LLMResponse(
                content=None,
                tool_calls=(
                    ToolCallRequest(
                        id="mock-call-1",
                        name="search_symbol",
                        arguments={"query": query},
                    ),
                ),
                model="mock-investigator-v1",
            )

        # Turn 2: inspect search_symbol output; abstain if empty, else read_span on top hit.
        if len(tool_msgs) == 1:
            payload = _unwrap_tool_json(tool_msgs[0].content)
            results = payload.get("results") or []
            if not results:
                query = _extract_search_query(user_question)
                abstain = StructuredAnswer(
                    answer_summary=(
                        f"No indexed symbols matched {query!r} in commit {commit_sha[:12]}."
                    ),
                    claims=[
                        Claim(
                            id="c1",
                            text=(
                                f"Evidence for {query!r} was not found in the indexed repository."
                            ),
                            kind=ClaimKind.NOT_FOUND,
                            citations=[],
                            identifiers=[],
                        )
                    ],
                    searched=[f"search_symbol:{query}"],
                )
                return LLMResponse(
                    content=abstain.model_dump_json(),
                    model="mock-investigator-v1",
                )

            top = results[0]
            start_line = int(top["start_line"])
            end_line = min(int(top["end_line"]), start_line + 79)
            return LLMResponse(
                content=None,
                tool_calls=(
                    ToolCallRequest(
                        id="mock-call-2",
                        name="read_span",
                        arguments={
                            "path": str(top["path"]),
                            "start": start_line,
                            "end": end_line,
                        },
                    ),
                ),
                model="mock-investigator-v1",
            )

        # Turn 3: emit a grounded StructuredAnswer from the search + read_span results.
        search_payload = _unwrap_tool_json(tool_msgs[0].content)
        span_payload = _unwrap_tool_json(tool_msgs[1].content)
        results = search_payload.get("results") or []
        top = results[0] if results else {}
        path = str(span_payload.get("path") or top.get("path") or "")
        start_line = int(span_payload.get("start") or top.get("start_line") or 1)
        end_line = int(span_payload.get("end") or top.get("end_line") or start_line)
        qname = str(top.get("qualified_name") or "")
        short_name = qname.rsplit(".", 1)[-1] if qname else ""

        answer = StructuredAnswer(
            answer_summary=(
                f"{qname or path} is defined in {path} (lines {start_line}-{end_line}) "
                f"in commit {commit_sha[:12]}."
            ),
            claims=[
                Claim(
                    id="c1",
                    text=(
                        f"{qname or path} is located in {path} at lines {start_line}-{end_line}."
                    ),
                    kind=ClaimKind.FACT,
                    citations=[
                        ClaimCitation(
                            revision=commit_sha,
                            path=path,
                            start_line=start_line,
                            end_line=end_line,
                        )
                    ],
                    identifiers=[short_name] if short_name else [],
                )
            ],
            searched=[
                f"search_symbol:{_extract_search_query(user_question)}",
                f"read_span:{path}",
            ],
        )
        return LLMResponse(
            content=answer.model_dump_json(),
            model="mock-investigator-v1",
        )

    return MockLLMProvider(handler=_handler, model_name="mock-investigator-v1")


def resolve_eval_provider(
    provider_mode: ProviderMode,
    *,
    commit_sha: str,
    model: str | None = None,
) -> tuple[LLMProvider, Literal["real", "mock"]]:
    """Resolve an ``LLMProvider`` according to ``provider_mode``."""
    if provider_mode == "mock":
        return build_offline_mock_provider(commit_sha), "mock"
    if provider_mode == "gemini":
        return GeminiLLMProvider(model=model or DEFAULT_GEMINI_MODEL), "real"
    # auto: use Gemini if GEMINI_API_KEY is present, else offline mock.
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return GeminiLLMProvider(model=model or DEFAULT_GEMINI_MODEL), "real"
    return build_offline_mock_provider(commit_sha), "mock"


def _serialize_verified_claims(verified: VerifiedAnswer) -> tuple[dict[str, Any], ...]:
    items: list[dict[str, Any]] = []
    for vc in verified.claims:
        items.append(
            {
                "id": vc.claim.id,
                "kind": vc.claim.kind.value,
                "text": vc.claim.text,
                "status": vc.status.value,
                "reason": vc.reason,
                "failures": [f.value for f in vc.failures],
                "identifiers": list(vc.claim.identifiers),
                "citations": [
                    {
                        "revision": c.citation.revision,
                        "path": c.citation.path,
                        "start_line": c.citation.start_line,
                        "end_line": c.citation.end_line,
                        "valid": c.valid,
                        "failures": [f.value for f in c.failures],
                    }
                    for c in vc.citations
                ],
            }
        )
    return tuple(items)


def _serialize_trace(trace: Sequence[ToolTraceStep]) -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "step_index": step.step_index,
            "tool_name": step.tool_name,
            "arguments": step.arguments,
            "summary": step.summary,
            "latency_ms": round(step.latency_ms, 2),
            "ok": step.ok,
        }
        for step in trace
    )


def evaluate_answers(
    dataset: BenchmarkDataset,
    checkout_dir: Path,
    *,
    split: EvalSplit = "test",
    provider: LLMProvider | None = None,
    provider_mode: ProviderMode = "auto",
    model: str | None = None,
    agent_config: InvestigatorConfig | None = None,
    scan_limits: ScanLimits | None = None,
    rubric_sample_size: int | None = None,
) -> AnswerQualityReport:
    """Index ``checkout_dir`` in memory and run InvestigatorAgent + ClaimVerifier on ``split``."""
    questions = dataset.by_split(split)
    if not questions:
        raise ValueError(f"Benchmark dataset {dataset.repo_name!r} has no questions in {split!r}")

    if provider is not None:
        resolved_provider = provider
        resolved_mode: Literal["real", "mock"] = (
            "mock" if provider.provider_name == "mock" else "real"
        )
    else:
        resolved_provider, resolved_mode = resolve_eval_provider(
            provider_mode,
            commit_sha=dataset.commit_sha,
            model=model,
        )

    conn = connect(":memory:")
    try:
        apply_migrations(conn)
        store = Store(conn)

        report = scan_snapshot(checkout_dir, scan_limits or ScanLimits())
        registry = ParserRegistry([PythonTreeSitterParser()])
        parse_results, coverage = parse_snapshot(checkout_dir, report.allowed, registry)

        repo_row = store.add_repository(
            RepositoryIn(
                canonical_url=dataset.canonical_url,
                display_name=dataset.repo_name,
            )
        )
        rev = store.add_revision(
            RevisionIn(
                repository_id=repo_row.id,
                commit_sha=dataset.commit_sha,
                parser_version="0.6.0",
                config_hash=f"eval-answers-{resolved_provider.provider_name}",
            )
        )
        store.save_files_atomic(
            rev.id,
            [
                FileIn(
                    revision_id=rev.id,
                    path=af.path,
                    language=af.language,
                    size_bytes=af.size_bytes,
                    content_hash=af.content_hash,
                )
                for af in report.allowed
            ],
        )
        edges = collect_revision_edges(parse_results)
        store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in parse_results})
        store.set_revision_parser_coverage(rev.id, coverage)
        persist_parsed_revision(store, rev.id, checkout_dir, report.allowed, parse_results, edges)
        rev_graph = build_revision_graph(store, rev.id)

        files_by_id = {f.id: f.path for f in store.list_files(rev.id) if f.skip_reason is None}
        syms_by_id = {s.id: s for s in store.list_symbols(rev.id)}
        chunks: list[ChunkSpec] = []
        for chunk in store.list_chunks(rev.id):
            cpath = files_by_id.get(chunk.file_id)
            if cpath is None:
                continue
            sym = syms_by_id.get(chunk.symbol_id) if chunk.symbol_id is not None else None
            chunks.append(
                ChunkSpec(
                    path=cpath,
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
        lex_index = LexicalIndex(store.conn)
        lex_index.index_chunks(rev.id, chunks)
        retriever = HybridRetriever(
            revision_id=rev.id,
            chunks=chunks,
            lexical_index=lex_index,
            graph=rev_graph,
            store=store,
            config=HybridConfig(enable_vector=False, enable_graph_expansion=True),
        )

        toolbox = InvestigatorToolbox(
            store,
            rev.id,
            retriever=retriever,
            graph=rev_graph,
            snapshot_root=checkout_dir,
        )
        verifier = ClaimVerifier(
            store,
            rev.id,
            graph=rev_graph,
            snapshot_root=checkout_dir,
        )
        agent = InvestigatorAgent(
            resolved_provider,
            toolbox,
            store,
            config=agent_config or InvestigatorConfig(),
        )

        per_question: list[QuestionAnswerEval] = []
        for q in questions:
            per_question.append(_evaluate_one_question(agent, verifier, q))

        return _aggregate_answer_report(
            dataset=dataset,
            split=split,
            provider_name=resolved_provider.provider_name,
            provider_mode=resolved_mode,
            model_name=resolved_provider.model_name,
            per_question=per_question,
            rubric_sample_size=rubric_sample_size,
        )
    finally:
        conn.close()


def _evaluate_one_question(
    agent: InvestigatorAgent,
    verifier: ClaimVerifier,
    question: BenchmarkQuestion,
) -> QuestionAnswerEval:
    t0 = time.perf_counter()
    try:
        inv = agent.investigate(question.question)
        verified = verifier.verify_answer(inv.answer)
    except (InvalidModelOutputError, LLMProviderError) as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return QuestionAnswerEval(
            question_id=question.id,
            question=question.question,
            split=question.split,
            answerable=question.answerable,
            category=question.category,
            investigation_status="error",
            abstained=False,
            answer_summary="",
            tool_calls_used=0,
            tokens_used=0,
            latency_ms=elapsed_ms,
            total_citations=0,
            valid_citations=0,
            total_claims=0,
            verified_claims=0,
            partial_claims=0,
            inference_claims=0,
            unverified_claims=0,
            not_found_claims=0,
            expected_file_hit=False if question.answerable else None,
            claims_detail=(),
            trace_detail=(),
            error=str(exc),
        )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    all_citations = [c for vc in verified.claims for c in vc.citations]
    valid_citations = sum(1 for c in all_citations if c.valid)

    abstained = inv.status == "abstained" or (
        len(verified.claims) > 0
        and all(vc.status is VerificationStatus.NOT_FOUND for vc in verified.claims)
    )

    expected_file_hit: bool | None = None
    if question.answerable:
        expected_set = set(question.expected_files)
        cited_valid_paths = {c.citation.path for c in all_citations if c.valid}
        expected_file_hit = bool(expected_set & cited_valid_paths)

    return QuestionAnswerEval(
        question_id=question.id,
        question=question.question,
        split=question.split,
        answerable=question.answerable,
        category=question.category,
        investigation_status=inv.status,
        abstained=abstained,
        answer_summary=verified.answer_summary,
        tool_calls_used=inv.tool_calls_used,
        tokens_used=inv.tokens_used,
        latency_ms=elapsed_ms,
        total_citations=len(all_citations),
        valid_citations=valid_citations,
        total_claims=len(verified.claims),
        verified_claims=verified.status_counts[VerificationStatus.VERIFIED.value],
        partial_claims=verified.status_counts[VerificationStatus.PARTIAL.value],
        inference_claims=verified.status_counts[VerificationStatus.INFERENCE.value],
        unverified_claims=verified.status_counts[VerificationStatus.UNVERIFIED.value],
        not_found_claims=verified.status_counts[VerificationStatus.NOT_FOUND.value],
        expected_file_hit=expected_file_hit,
        claims_detail=_serialize_verified_claims(verified),
        trace_detail=_serialize_trace(inv.trace),
    )


def _aggregate_answer_report(
    *,
    dataset: BenchmarkDataset,
    split: EvalSplit,
    provider_name: str,
    provider_mode: Literal["real", "mock"],
    model_name: str,
    per_question: Sequence[QuestionAnswerEval],
    rubric_sample_size: int | None,
) -> AnswerQualityReport:
    answerable_qs = [q for q in per_question if q.answerable]
    unanswerable_qs = [q for q in per_question if not q.answerable]

    total_citations = sum(q.total_citations for q in per_question)
    valid_citations = sum(q.valid_citations for q in per_question)
    total_claims = sum(q.total_claims for q in per_question)
    verified_claims = sum(q.verified_claims for q in per_question)
    partial_claims = sum(q.partial_claims for q in per_question)
    inference_claims = sum(q.inference_claims for q in per_question)
    unverified_claims = sum(q.unverified_claims for q in per_question)
    not_found_claims = sum(q.not_found_claims for q in per_question)
    non_abstention_claims = total_claims - not_found_claims

    unanswerable_abstained = sum(1 for q in unanswerable_qs if q.abstained)
    answerable_abstained = sum(1 for q in answerable_qs if q.abstained)
    error_count = sum(1 for q in per_question if q.error is not None)

    citation_precision = valid_citations / total_citations if total_citations > 0 else 0.0
    verified_claim_rate = (
        verified_claims / non_abstention_claims if non_abstention_claims > 0 else 0.0
    )
    unsupported_claim_rate = (
        (unverified_claims + partial_claims) / non_abstention_claims
        if non_abstention_claims > 0
        else 0.0
    )
    unverified_claim_rate = (
        unverified_claims / non_abstention_claims if non_abstention_claims > 0 else 0.0
    )
    abstention_accuracy = unanswerable_abstained / len(unanswerable_qs) if unanswerable_qs else 0.0
    false_abstention_rate = answerable_abstained / len(answerable_qs) if answerable_qs else 0.0

    sample_n = (
        min(rubric_sample_size, len(per_question))
        if rubric_sample_size is not None
        else len(per_question)
    )

    return AnswerQualityReport(
        repo_name=dataset.repo_name,
        canonical_url=dataset.canonical_url,
        commit_sha=dataset.commit_sha,
        split=split,
        provider_name=provider_name,
        provider_mode=provider_mode,
        model_name=model_name,
        question_count=len(per_question),
        answerable_count=len(answerable_qs),
        unanswerable_count=len(unanswerable_qs),
        citation_precision=citation_precision,
        verified_claim_rate=verified_claim_rate,
        unsupported_claim_rate=unsupported_claim_rate,
        unverified_claim_rate=unverified_claim_rate,
        abstention_accuracy=abstention_accuracy,
        false_abstention_rate=false_abstention_rate,
        total_citations=total_citations,
        valid_citations=valid_citations,
        total_claims=total_claims,
        non_abstention_claims=non_abstention_claims,
        verified_claims=verified_claims,
        partial_claims=partial_claims,
        inference_claims=inference_claims,
        unverified_claims=unverified_claims,
        not_found_claims=not_found_claims,
        unanswerable_abstained=unanswerable_abstained,
        answerable_abstained=answerable_abstained,
        error_count=error_count,
        human_review_status="not_reviewed",
        rubric_sample_size=sample_n,
        per_question=tuple(per_question),
    )


def format_answer_eval_markdown(report: AnswerQualityReport) -> str:
    """Format an ``AnswerQualityReport`` as a concise GitHub-flavored Markdown summary."""
    mode_banner = (
        "MOCK OFFLINE BASELINE (not a real LLM; re-run with `--provider gemini` and "
        "`GEMINI_API_KEY` for live LLM measurements)"
        if report.provider_mode == "mock"
        else f"REAL LLM ({report.provider_name} / `{report.model_name}`)"
    )
    lines = [
        f"# Answer-Quality Evaluation ({report.repo_name} @ `{report.commit_sha[:12]}`, "
        f"`{report.split}` split)",
        "",
        f"- **Provider mode:** {mode_banner}",
        f"- **Model:** `{report.model_name}`",
        f"- **Sample size:** {report.question_count} questions "
        f"({report.answerable_count} answerable, {report.unanswerable_count} unanswerable)",
        f"- **Human review status:** `{report.human_review_status}` "
        f"(rubric sample size: {report.rubric_sample_size})",
        "",
        "| Metric | Value | Counts |",
        "| :--- | ---: | :--- |",
        f"| Citation precision | {report.citation_precision:.4f} | "
        f"{report.valid_citations} / {report.total_citations} valid citations |",
        f"| Verified-claim rate | {report.verified_claim_rate:.4f} | "
        f"{report.verified_claims} / {report.non_abstention_claims} non-abstention claims |",
        f"| Unsupported-claim rate | {report.unsupported_claim_rate:.4f} | "
        f"{report.unverified_claims + report.partial_claims} / {report.non_abstention_claims} "
        f"(unverified={report.unverified_claims}, partial={report.partial_claims}) |",
        f"| Abstention accuracy (unanswerable) | {report.abstention_accuracy:.4f} | "
        f"{report.unanswerable_abstained} / {report.unanswerable_count} abstained |",
        f"| False abstention rate (answerable) | {report.false_abstention_rate:.4f} | "
        f"{report.answerable_abstained} / {report.answerable_count} abstained |",
        "",
        "| Question ID | Answerable | Status | Abstained | Citations (valid/total) "
        "| Verified Claims | Expected File Hit |",
        "| :--- | :---: | :--- | :---: | ---: | ---: | :---: |",
    ]
    for q in report.per_question:
        hit_str = "-" if q.expected_file_hit is None else ("yes" if q.expected_file_hit else "no")
        lines.append(
            f"| `{q.question_id}` | {'yes' if q.answerable else 'no'} | `{q.investigation_status}` "
            f"| {'yes' if q.abstained else 'no'} | {q.valid_citations}/{q.total_citations} "
            f"| {q.verified_claims}/{q.total_claims} | {hit_str} |"
        )
    return "\n".join(lines) + "\n"


def format_human_rubric_sheet(report: AnswerQualityReport) -> str:
    """Generate a human-scoring rubric sheet for a sample of evaluated answers."""
    sample = report.per_question[: report.rubric_sample_size]
    lines = [
        f"# Human Answer-Quality Rubric Sheet ({report.repo_name} @ `{report.commit_sha[:12]}`)",
        "",
        f"- **Review status:** `NOT YET HUMAN-REVIEWED` (`{report.human_review_status}`)",
        f"- **Sample size:** {len(sample)} of {report.question_count} `{report.split}`-split "
        "questions",
        f"- **Provider / model:** `{report.provider_name}` (`{report.model_name}`, "
        f"mode=`{report.provider_mode}`)",
        "- **Source artifact:** `eval/results/answers.json`",
        "",
        "## Scoring Rubric",
        "",
        "- **Correctness (0-2):** 0 = factually wrong or hallucinated, 1 = partially accurate, "
        "2 = accurate against the pinned commit.",
        "- **Completeness (0-2):** 0 = misses the core mechanism, 1 = identifies entry symbol "
        "only, 2 = explains the full mechanism asked.",
        "- **Citation Grounding (0-2):** 0 = invalid/irrelevant citations, 1 = valid file but "
        "coarse span, 2 = exact lines directly support the claim.",
        "- **Abstention Appropriateness (`Pass`/`Fail`/`N/A`):** For unanswerable questions, "
        "`Pass` if the system abstained cleanly without inventing symbols.",
        "",
        "## Scoreboard (To Be Filled by Human Reviewer)",
        "",
        "| Question ID | Answerable | Correctness (0-2) | Completeness (0-2) "
        "| Citation Grounding (0-2) | Abstention | Reviewer Notes |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for q in sample:
        lines.append(
            f"| `{q.question_id}` | {'yes' if q.answerable else 'no'} | _TBD_ | _TBD_ | _TBD_ "
            "| _TBD_ | _not yet reviewed_ |"
        )

    lines.extend(["", "## Sampled Answers for Review", ""])
    for idx, q in enumerate(sample, start=1):
        kind_label = "answerable" if q.answerable else "unanswerable"
        lines.extend(
            [
                f"### {idx}. `{q.question_id}` ({kind_label})",
                "",
                f"- **Question:** {q.question}",
                f"- **Status:** `{q.investigation_status}` (abstained=`{q.abstained}`, "
                f"tool_calls={q.tool_calls_used})",
                f"- **Answer summary:** {q.answer_summary or '(empty)'}",
                "- **Verified claims:**",
            ]
        )
        if not q.claims_detail:
            lines.append("  - _(no claims emitted)_")
        else:
            for c in q.claims_detail:
                cites = ", ".join(
                    f"`{ci['path']}:{ci['start_line']}-{ci['end_line']}`"
                    f" ({'valid' if ci['valid'] else 'invalid'})"
                    for ci in c["citations"]
                )
                cite_part = f" — citations: {cites}" if cites else ""
                lines.append(f"  - `[{c['status']}]` ({c['kind']}) {c['text']}{cite_part}")
        lines.append("")
    return "\n".join(lines)


def write_answer_eval_outputs(
    report: AnswerQualityReport,
    output_dir: Path,
) -> tuple[Path, Path, Path]:
    """Write ``answers.json``, ``answers.md``, and ``human_rubric_answers.md``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "answers.json"
    md_path = output_dir / "answers.md"
    rubric_path = output_dir / "human_rubric_answers.md"
    json_path.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(format_answer_eval_markdown(report), encoding="utf-8")
    rubric_path.write_text(format_human_rubric_sheet(report), encoding="utf-8")
    return json_path, md_path, rubric_path


def run_answer_eval_from_paths(
    *,
    dataset_path: Path,
    output_dir: Path,
    split: EvalSplit = "test",
    provider_mode: ProviderMode = "auto",
    model: str | None = None,
    checkout_dir: Path | None = None,
    cache_dir: Path | None = None,
    offline: bool = False,
    rubric_sample_size: int | None = None,
) -> tuple[AnswerQualityReport, Path, Path, Path]:
    """Load dataset, resolve pinned checkout, evaluate answers, and write all artifacts."""
    dataset = load_benchmark_dataset(dataset_path)
    resolved_checkout = (
        checkout_dir
        if checkout_dir is not None
        else ensure_dataset_checkout(
            dataset,
            cache_dir or (dataset_path.parents[1] / ".cache" / "repos"),
            offline=offline,
        )
    )
    report = evaluate_answers(
        dataset,
        resolved_checkout,
        split=split,
        provider_mode=provider_mode,
        model=model,
        rubric_sample_size=rubric_sample_size,
    )
    json_path, md_path, rubric_path = write_answer_eval_outputs(report, output_dir)
    return report, json_path, md_path, rubric_path
