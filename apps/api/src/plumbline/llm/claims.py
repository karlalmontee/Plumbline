"""Structured claim and answer schemas with strict validation (spec §5, step 29).

Invalid model output is ALWAYS rejected with ``InvalidModelOutputError`` and never
silently repaired (no stripping markdown fences, no guessing missing fields).
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from plumbline.db.models import SHA_PATTERN


class InvalidModelOutputError(ValueError):
    """Raised when an LLM response is not valid, strict ``StructuredAnswer`` JSON."""


class ClaimKind(StrEnum):
    """Epistemic status assigned by the model before deterministic verification."""

    FACT = "fact"
    INFERENCE = "inference"
    NOT_FOUND = "not_found"


class _StrictModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ClaimCitation(_StrictModel):
    """A pinned-revision source span cited to support a claim."""

    revision: str = Field(pattern=SHA_PATTERN)
    path: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    symbol: str | None = None

    @field_validator("path")
    @classmethod
    def _relative_posix_path(cls, v: str) -> str:
        if v.startswith("/") or "\\" in v or ".." in v.split("/"):
            raise ValueError("path must be a relative POSIX path without '..' segments")
        return v

    @model_validator(mode="after")
    def _check_span(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line")
        return self


class GraphEdgeClaim(_StrictModel):
    """Optional structured relationship claim (e.g. 'A CALLS B') for graph verification."""

    source: str = Field(min_length=1)
    target: str = Field(min_length=1)
    edge_type: str = Field(min_length=1)


class Claim(_StrictModel):
    """One atomic claim in an investigator answer."""

    id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    kind: ClaimKind
    citations: list[ClaimCitation] = Field(default_factory=list)
    identifiers: list[str] = Field(default_factory=list)
    edge_claims: list[GraphEdgeClaim] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_kind_citations(self) -> Self:
        if self.kind is ClaimKind.FACT and not self.citations:
            raise ValueError("fact claims must include at least one citation")
        if self.kind is ClaimKind.NOT_FOUND and self.citations:
            raise ValueError("not_found claims must not include citations")
        return self


class StructuredAnswer(_StrictModel):
    """Top-level structured JSON response returned by the investigator model."""

    answer_summary: str = Field(min_length=1)
    claims: list[Claim] = Field(min_length=1)
    searched: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_unique_claim_ids(self) -> Self:
        seen: set[str] = set()
        for claim in self.claims:
            if claim.id in seen:
                raise ValueError(f"duplicate claim id: {claim.id!r}")
            seen.add(claim.id)
        return self


def parse_structured_answer(raw_text: str | None) -> StructuredAnswer:
    """Strictly parse and validate raw model output as ``StructuredAnswer`` JSON.

    Does NOT strip markdown fences, prose prefixes, or trailing commentary — any non-JSON
    or schema-invalid output raises ``InvalidModelOutputError``.
    """
    if raw_text is None or not raw_text.strip():
        raise InvalidModelOutputError("Model returned empty output; expected valid claims JSON.")

    # Reject markdown code fences or prose wrapping explicitly without attempting repair.
    stripped = raw_text.strip()
    if not stripped.startswith("{") or not stripped.endswith("}"):
        raise InvalidModelOutputError(
            "Model output must be a single raw JSON object with no surrounding prose or fences."
        )

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise InvalidModelOutputError(f"Model output is not valid JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise InvalidModelOutputError(
            f"Expected JSON object for StructuredAnswer, got {type(parsed).__name__}."
        )

    try:
        return StructuredAnswer.model_validate(parsed)
    except ValidationError as exc:
        raise InvalidModelOutputError(f"Claims schema validation failed: {exc}") from exc
