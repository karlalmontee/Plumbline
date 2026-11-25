"""Bounded tool-using investigator agent with trace persistence and abstention (step 30)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from plumbline.agent.tools import InvestigatorToolbox
from plumbline.db.store import Store
from plumbline.llm.claims import (
    Claim,
    ClaimKind,
    InvalidModelOutputError,
    StructuredAnswer,
    parse_structured_answer,
)
from plumbline.llm.prompts import build_system_prompt
from plumbline.llm.provider import LLMProvider, Message
from plumbline.search.hybrid import estimate_tokens
from plumbline.security.secrets import redact

MAX_TOOL_CALLS_LIMIT = 8
DEFAULT_TOKEN_BUDGET = 12000

InvestigationStatus = Literal["completed", "budget_exhausted", "abstained"]


@dataclass(frozen=True, slots=True)
class InvestigatorConfig:
    """Hard guardrails for one agentic investigation."""

    max_tool_calls: int = MAX_TOOL_CALLS_LIMIT
    token_budget: int = DEFAULT_TOKEN_BUDGET
    temperature: float = 0.0

    def __post_init__(self) -> None:
        if self.max_tool_calls < 1 or self.max_tool_calls > MAX_TOOL_CALLS_LIMIT:
            raise ValueError(f"max_tool_calls must be in [1, {MAX_TOOL_CALLS_LIMIT}]")
        if self.token_budget < 100:
            raise ValueError("token_budget must be >= 100")


@dataclass(frozen=True, slots=True)
class ToolTraceStep:
    """One executed tool call recorded in the investigation trace."""

    step_index: int
    tool_name: str
    arguments: dict[str, Any]
    summary: str
    latency_ms: float
    ok: bool


@dataclass(frozen=True, slots=True)
class InvestigationResult:
    """Structured outcome of an investigator run, including persisted trace steps."""

    investigation_id: str
    revision_id: int
    commit_sha: str
    question: str
    status: InvestigationStatus
    answer: StructuredAnswer
    trace: tuple[ToolTraceStep, ...]
    tool_calls_used: int
    tokens_used: int
    missing_note: str | None = None


def _redact_answer(answer: StructuredAnswer) -> StructuredAnswer:
    """Defense-in-depth redaction of secrets in model-emitted structured answers."""
    safe_claims = [
        Claim(
            id=c.id,
            text=redact(c.text),
            kind=c.kind,
            citations=c.citations,
            identifiers=[redact(ident) for ident in c.identifiers],
            edge_claims=c.edge_claims,
        )
        for c in answer.claims
    ]
    return StructuredAnswer(
        answer_summary=redact(answer.answer_summary),
        claims=safe_claims,
        searched=[redact(s) for s in answer.searched],
    )


def _collect_searched_terms(trace: list[ToolTraceStep]) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for step in trace:
        for key in ("query", "path", "symbol_id"):
            val = step.arguments.get(key)
            if val is not None:
                label = f"{step.tool_name}:{val}"
                if label not in seen:
                    seen.add(label)
                    terms.append(label)
    return terms


class InvestigatorAgent:
    """Tool-using codebase investigator with strict call/token budgets and SQLite trace."""

    def __init__(
        self,
        provider: LLMProvider,
        toolbox: InvestigatorToolbox,
        store: Store,
        *,
        config: InvestigatorConfig | None = None,
    ) -> None:
        self._provider = provider
        self._toolbox = toolbox
        self._store = store
        self._cfg = config or InvestigatorConfig()

    def _budget_exhausted_answer(
        self,
        messages: list[Message],
        trace: list[ToolTraceStep],
        reason: str,
    ) -> StructuredAnswer:
        searched = _collect_searched_terms(trace)
        final_prompt = Message(
            role="user",
            content=(
                f"Investigation budget exhausted ({reason}). "
                "Do not call any more tools. Return ONLY valid StructuredAnswer JSON containing "
                "what you have verified so far, or a not_found claim stating what is missing."
            ),
        )
        try:
            resp = self._provider.generate(
                [*messages, final_prompt],
                tools=(),
                json_mode=True,
                temperature=self._cfg.temperature,
            )
            return _redact_answer(parse_structured_answer(resp.content))
        except (InvalidModelOutputError, RuntimeError):
            return _redact_answer(
                StructuredAnswer(
                    answer_summary=(
                        f"Investigation stopped because {reason}. Returning what was searched."
                    ),
                    claims=[
                        Claim(
                            id="budget-1",
                            text=(
                                f"Insufficient verified evidence before budget limit ({reason}); "
                                "narrow the question to a specific file or symbol."
                            ),
                            kind=ClaimKind.NOT_FOUND,
                            citations=[],
                            identifiers=[],
                        )
                    ],
                    searched=searched,
                )
            )

    def investigate(
        self,
        question: str,
        *,
        investigation_id: str | None = None,
    ) -> InvestigationResult:
        """Run a bounded tool-using investigation and persist every step to ``tool_calls``."""
        inv_id = investigation_id or uuid.uuid4().hex
        sys_prompt = build_system_prompt(self._toolbox.commit_sha)
        messages: list[Message] = [
            Message(role="system", content=sys_prompt),
            Message(role="user", content=question),
        ]
        tokens_used = estimate_tokens(sys_prompt) + estimate_tokens(question)
        trace: list[ToolTraceStep] = []
        tools = self._toolbox.tool_definitions()

        while True:
            if len(trace) >= self._cfg.max_tool_calls:
                reason = f"maximum tool calls ({self._cfg.max_tool_calls}) reached"
                answer = self._budget_exhausted_answer(messages, trace, reason)
                return InvestigationResult(
                    investigation_id=inv_id,
                    revision_id=self._toolbox.revision_id,
                    commit_sha=self._toolbox.commit_sha,
                    question=question,
                    status="budget_exhausted",
                    answer=answer,
                    trace=tuple(trace),
                    tool_calls_used=len(trace),
                    tokens_used=tokens_used,
                    missing_note=reason,
                )

            if tokens_used >= self._cfg.token_budget:
                reason = f"token budget ({self._cfg.token_budget}) reached"
                answer = self._budget_exhausted_answer(messages, trace, reason)
                return InvestigationResult(
                    investigation_id=inv_id,
                    revision_id=self._toolbox.revision_id,
                    commit_sha=self._toolbox.commit_sha,
                    question=question,
                    status="budget_exhausted",
                    answer=answer,
                    trace=tuple(trace),
                    tool_calls_used=len(trace),
                    tokens_used=tokens_used,
                    missing_note=reason,
                )

            resp = self._provider.generate(
                messages,
                tools=tools,
                json_mode=False,
                temperature=self._cfg.temperature,
            )
            if resp.content:
                tokens_used += estimate_tokens(resp.content)

            if not resp.tool_calls:
                answer = _redact_answer(parse_structured_answer(resp.content))
                all_not_found = all(c.kind is ClaimKind.NOT_FOUND for c in answer.claims)
                if all_not_found and not answer.searched:
                    searched = _collect_searched_terms(trace)
                    answer = StructuredAnswer(
                        answer_summary=answer.answer_summary,
                        claims=answer.claims,
                        searched=[redact(s) for s in searched],
                    )
                status: InvestigationStatus = "abstained" if all_not_found else "completed"
                return InvestigationResult(
                    investigation_id=inv_id,
                    revision_id=self._toolbox.revision_id,
                    commit_sha=self._toolbox.commit_sha,
                    question=question,
                    status=status,
                    answer=answer,
                    trace=tuple(trace),
                    tool_calls_used=len(trace),
                    tokens_used=tokens_used,
                )

            for call in resp.tool_calls:
                if len(trace) >= self._cfg.max_tool_calls:
                    break
                if tokens_used >= self._cfg.token_budget:
                    break

                exec_res = self._toolbox.execute(call.name, call.arguments)
                step_idx = len(trace) + 1
                self._store.add_tool_call(
                    investigation_id=inv_id,
                    revision_id=self._toolbox.revision_id,
                    step_index=step_idx,
                    tool_name=exec_res.tool_name,
                    arguments=exec_res.arguments,
                    summary=exec_res.summary,
                    latency_ms=exec_res.latency_ms,
                )
                trace.append(
                    ToolTraceStep(
                        step_index=step_idx,
                        tool_name=exec_res.tool_name,
                        arguments=exec_res.arguments,
                        summary=exec_res.summary,
                        latency_ms=exec_res.latency_ms,
                        ok=exec_res.ok,
                    )
                )
                messages.append(
                    Message(
                        role="tool",
                        content=exec_res.wrapped_output,
                        tool_name=exec_res.tool_name,
                        tool_call_id=call.id,
                    )
                )
                tokens_used += estimate_tokens(exec_res.wrapped_output)
