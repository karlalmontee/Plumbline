"""Typed models mirroring the SQLite schema (spec section 12).

``*In`` models are what callers provide on insert; the plain models add database-assigned fields.
Validation here mirrors the CHECK constraints in the migrations: the DB is the last line of
defence, these models are the first.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SHA_PATTERN = r"^[0-9a-f]{40}$"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ------------------------------------------------------------------------------------- enums


class RevisionStatus(StrEnum):
    PENDING = "pending"
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class ParseStatus(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    FAILED = "failed"


class SymbolKind(StrEnum):
    MODULE = "module"
    CLASS = "class"
    FUNCTION = "function"
    METHOD = "method"


class EdgeType(StrEnum):
    IMPORTS = "IMPORTS"
    DEFINES = "DEFINES"
    CALLS = "CALLS"
    EXTENDS = "EXTENDS"
    ROUTES_TO = "ROUTES_TO"
    REFERENCES = "REFERENCES"
    CO_CHANGES_WITH = "CO_CHANGES_WITH"


class EdgeOrigin(StrEnum):
    PARSER = "parser"
    RESOLVER = "resolver"
    HEURISTIC = "heuristic"
    HISTORY = "history"


class ResolutionMethod(StrEnum):
    LOCAL_SCOPE = "local_scope"
    IMPORT_MAP = "import_map"
    MODULE_ATTR = "module_attr"
    REEXPORT = "reexport"
    SELF_METHOD = "self_method"
    INHERITANCE = "inheritance"
    TEXTUAL = "textual"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


# ------------------------------------------------------------------------------- span helper


class _Span(_Model):
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)

    @model_validator(mode="after")
    def _check_span(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line")
        return self


# ------------------------------------------------------------------------------------ models


class RepositoryIn(_Model):
    provider: Literal["github"] = "github"
    canonical_url: str = Field(pattern=r"^https://")
    display_name: str = Field(min_length=1)


class Repository(RepositoryIn):
    id: int
    created_at: datetime


class StatusCoverage(_Model):
    files: int = Field(default=0, ge=0)
    lines: int = Field(default=0, ge=0)


class ParserCoverage(_Model):
    ok: StatusCoverage = Field(default_factory=StatusCoverage)
    partial: StatusCoverage = Field(default_factory=StatusCoverage)
    failed: StatusCoverage = Field(default_factory=StatusCoverage)
    unsupported: StatusCoverage = Field(default_factory=StatusCoverage)
    total_files: int = Field(default=0, ge=0)
    total_lines: int = Field(default=0, ge=0)
    by_language: dict[str, dict[str, int]] = Field(default_factory=dict)
    unsupported_frameworks: list[str] = Field(default_factory=list)


class RevisionIn(_Model):
    repository_id: int
    commit_sha: str = Field(pattern=SHA_PATTERN)
    branch_label: str | None = None
    parser_version: str
    config_hash: str = Field(min_length=1)
    status: RevisionStatus = RevisionStatus.PENDING
    indexed_at: datetime | None = None
    parser_coverage: ParserCoverage | None = None


class Revision(RevisionIn):
    id: int


class FileIn(_Model):
    revision_id: int
    path: str = Field(min_length=1)
    language: str | None = None
    size_bytes: int = Field(ge=0)
    content_hash: str | None = None
    parse_status: ParseStatus | None = None
    skip_reason: str | None = None

    @field_validator("path")
    @classmethod
    def _relative_posix_path(cls, v: str) -> str:
        if v.startswith("/") or "\\" in v or ".." in v.split("/"):
            raise ValueError("path must be relative POSIX without '..' segments")
        return v


class File(FileIn):
    id: int


class SymbolIn(_Span):
    file_id: int
    name: str = Field(min_length=1)
    qualified_name: str = Field(min_length=1)
    kind: SymbolKind
    signature: str | None = None
    docstring: str | None = None


class Symbol(SymbolIn):
    id: int


class EdgeIn(_Model):
    revision_id: int
    source_id: int
    target_id: int
    edge_type: EdgeType
    origin: EdgeOrigin
    resolution_method: ResolutionMethod | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_file_id: int | None = None
    evidence_start: int | None = Field(default=None, ge=1)
    evidence_end: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check_provenance(self) -> Self:
        if self.edge_type is EdgeType.CALLS and (
            self.origin is not EdgeOrigin.RESOLVER
            or self.resolution_method in (None, ResolutionMethod.TEXTUAL)
        ):
            raise ValueError("CALLS edges need origin=resolver and a non-textual method")
        if (self.edge_type is EdgeType.CO_CHANGES_WITH) != (self.origin is EdgeOrigin.HISTORY):
            raise ValueError("CO_CHANGES_WITH edges and origin=history go together")
        evidence = (self.evidence_file_id, self.evidence_start, self.evidence_end)
        if any(x is None for x in evidence) and any(x is not None for x in evidence):
            raise ValueError("evidence file/start/end are all-or-nothing")
        if (
            self.evidence_start is not None
            and self.evidence_end is not None
            and self.evidence_end < self.evidence_start
        ):
            raise ValueError("evidence_end must be >= evidence_start")
        return self


class Edge(EdgeIn):
    id: int


class ChunkIn(_Span):
    file_id: int
    symbol_id: int | None = None
    text: str
    header: str
    chunk_hash: str = Field(min_length=1)


class Chunk(ChunkIn):
    id: int


class JobIn(_Model):
    revision_id: int
    stage: str
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    status: JobStatus = JobStatus.QUEUED
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class Job(JobIn):
    id: int
    created_at: datetime
    updated_at: datetime
