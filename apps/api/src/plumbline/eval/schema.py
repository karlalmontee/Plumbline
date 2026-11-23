"""YAML benchmark schema and loaders for evaluation datasets and repositories (step 20)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from plumbline.db.models import SHA_PATTERN

EvalSplit = Literal["dev", "test"]
_GITHUB_URL_PATTERN = r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$"


def _validate_relative_posix_path(value: str) -> str:
    if not value or value.startswith("/") or "\\" in value or ".." in value.split("/"):
        raise ValueError("path must be a non-empty relative POSIX path without '..' segments")
    return value


class _EvalModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CitationSpan(_EvalModel):
    """A required source-code citation span supporting an answerable benchmark question."""

    path: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    symbol: str | None = None
    needs_review: bool = True

    @field_validator("path")
    @classmethod
    def _check_path(cls, v: str) -> str:
        return _validate_relative_posix_path(v)

    @model_validator(mode="after")
    def _check_span(self) -> Self:
        if self.end_line < self.start_line:
            raise ValueError("end_line must be >= start_line")
        return self


class BenchmarkQuestion(_EvalModel):
    """A single labelled question in a repository evaluation benchmark."""

    id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    split: EvalSplit
    answerable: bool
    expected_files: list[str] = Field(default_factory=list)
    expected_symbols: list[str] = Field(default_factory=list)
    required_citation_spans: list[CitationSpan] = Field(default_factory=list)
    category: str | None = None
    notes: str | None = None

    @field_validator("expected_files")
    @classmethod
    def _check_expected_files(cls, files: list[str]) -> list[str]:
        return [_validate_relative_posix_path(p) for p in files]

    @model_validator(mode="after")
    def _check_answerability(self) -> Self:
        if self.answerable:
            if not self.expected_files and not self.expected_symbols:
                raise ValueError(
                    "answerable question must specify at least one expected_files or "
                    "expected_symbols entry"
                )
            if not self.required_citation_spans:
                raise ValueError(
                    "answerable question must specify at least one required_citation_spans entry"
                )
        else:
            if self.expected_files or self.expected_symbols or self.required_citation_spans:
                raise ValueError(
                    "unanswerable question must have empty expected_files, expected_symbols, "
                    "and required_citation_spans"
                )
        return self


class BenchmarkDataset(_EvalModel):
    """A pinned-commit question benchmark for one repository."""

    version: int = Field(default=1, ge=1)
    repo_name: str = Field(min_length=1)
    canonical_url: str = Field(pattern=_GITHUB_URL_PATTERN)
    commit_sha: str = Field(pattern=SHA_PATTERN)
    description: str = ""
    questions: list[BenchmarkQuestion] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_unique_question_ids(self) -> Self:
        seen: set[str] = set()
        for q in self.questions:
            if q.id in seen:
                raise ValueError(f"duplicate question id: {q.id!r}")
            seen.add(q.id)
        return self

    def by_split(self, split: EvalSplit) -> list[BenchmarkQuestion]:
        return [q for q in self.questions if q.split == split]

    def answerable_questions(self) -> list[BenchmarkQuestion]:
        return [q for q in self.questions if q.answerable]

    def unanswerable_questions(self) -> list[BenchmarkQuestion]:
        return [q for q in self.questions if not q.answerable]

    def needs_review_span_count(self) -> int:
        return sum(
            1 for q in self.questions for span in q.required_citation_spans if span.needs_review
        )


class BenchmarkRepoRef(_EvalModel):
    """A candidate or selected benchmark repository pinned to a full commit SHA."""

    name: str = Field(min_length=1)
    canonical_url: str = Field(pattern=_GITHUB_URL_PATTERN)
    commit_sha: str = Field(pattern=SHA_PATTERN)
    ref_label: str = Field(min_length=1)
    selected: bool = False
    rationale: str = Field(min_length=1)


class BenchmarkReposManifest(_EvalModel):
    """Manifest of pinned benchmark repositories for offline cloning and indexing."""

    version: int = Field(default=1, ge=1)
    repos: list[BenchmarkRepoRef] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_unique_names(self) -> Self:
        seen: set[str] = set()
        for repo in self.repos:
            if repo.name in seen:
                raise ValueError(f"duplicate repo name: {repo.name!r}")
            seen.add(repo.name)
        return self

    def get(self, name: str) -> BenchmarkRepoRef:
        for repo in self.repos:
            if repo.name == name:
                return repo
        raise KeyError(f"benchmark repo {name!r} not found in manifest")


def load_benchmark_dataset(path: Path) -> BenchmarkDataset:
    """Load and validate a YAML question benchmark file."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {path}, got {type(raw).__name__}")
    return BenchmarkDataset.model_validate(raw)


def load_benchmark_repos(path: Path) -> BenchmarkReposManifest:
    """Load and validate a YAML benchmark repository manifest."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {path}, got {type(raw).__name__}")
    return BenchmarkReposManifest.model_validate(raw)
