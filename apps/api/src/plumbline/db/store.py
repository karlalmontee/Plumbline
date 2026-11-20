"""Thin repository layer over SQLite.

Each method is one small SQL statement plus model conversion. Integrity errors raised by SQLite are
re-raised as ``ConstraintViolation`` so callers never depend on ``sqlite3`` directly.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from plumbline.db.models import (
    Chunk,
    ChunkIn,
    Edge,
    EdgeIn,
    EdgeType,
    File,
    FileIn,
    Job,
    JobIn,
    JobStatus,
    Repository,
    RepositoryIn,
    Revision,
    RevisionIn,
    RevisionStatus,
    Symbol,
    SymbolIn,
)


class ConstraintViolationError(Exception):
    """A write was rejected by a database constraint (unique, foreign key, check, trigger)."""


class NotFoundError(LookupError):
    """No row with the requested key."""


# Backwards compatibility aliases
ConstraintViolation = ConstraintViolationError
NotFound = NotFoundError


@contextmanager
def _integrity() -> Iterator[None]:
    try:
        yield
    except sqlite3.IntegrityError as exc:
        raise ConstraintViolation(str(exc)) from exc


def _row(row: sqlite3.Row | None, what: str, key: object) -> dict[str, Any]:
    if row is None:
        raise NotFound(f"{what} {key!r} not found")
    return dict(row)


class Store:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    # ----------------------------------------------------------------------------- helpers

    def _insert(self, table: str, values: Mapping[str, object]) -> int:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        # Table and column names come from our own models, never from user input.
        sql = f"INSERT INTO {table} ({cols}) VALUES ({marks})"  # noqa: S608
        with _integrity(), self.conn:
            cur = self.conn.execute(sql, tuple(values.values()))
        assert cur.lastrowid is not None  # noqa: S101 - sqlite always sets it on INSERT
        return cur.lastrowid

    def _get(self, table: str, row_id: int) -> dict[str, Any]:
        row = self.conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()  # noqa: S608
        return _row(row, table, row_id)

    # -------------------------------------------------------------------------- repositories

    def add_repository(self, repo: RepositoryIn) -> Repository:
        return self.get_repository(self._insert("repositories", repo.model_dump(mode="json")))

    def get_repository(self, repository_id: int) -> Repository:
        return Repository.model_validate(self._get("repositories", repository_id))

    # ----------------------------------------------------------------------------- revisions

    def add_revision(self, rev: RevisionIn) -> Revision:
        return self.get_revision(self._insert("revisions", rev.model_dump(mode="json")))

    def get_revision(self, revision_id: int) -> Revision:
        return Revision.model_validate(self._get("revisions", revision_id))

    def find_revision(self, repository_id: int, commit_sha: str, config_hash: str) -> Revision:
        row = self.conn.execute(
            "SELECT * FROM revisions"
            " WHERE repository_id = ? AND commit_sha = ? AND config_hash = ?",
            (repository_id, commit_sha, config_hash),
        ).fetchone()
        return Revision.model_validate(_row(row, "revision", (repository_id, commit_sha)))

    def set_revision_status(self, revision_id: int, status: RevisionStatus) -> Revision:
        with _integrity(), self.conn:
            cur = self.conn.execute(
                "UPDATE revisions SET status = ?,"
                " indexed_at = CASE WHEN ? = 'ready'"
                "   THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now') ELSE indexed_at END"
                " WHERE id = ?",
                (status.value, status.value, revision_id),
            )
        if cur.rowcount == 0:
            raise NotFound(f"revisions {revision_id!r} not found")
        return self.get_revision(revision_id)

    # --------------------------------------------------------------------------------- files

    def add_file(self, file: FileIn) -> File:
        return self.get_file(self._insert("files", file.model_dump(mode="json")))

    def get_file(self, file_id: int) -> File:
        return File.model_validate(self._get("files", file_id))

    def list_files(self, revision_id: int) -> list[File]:
        rows = self.conn.execute(
            "SELECT * FROM files WHERE revision_id = ? ORDER BY path", (revision_id,)
        ).fetchall()
        return [File.model_validate(dict(r)) for r in rows]

    # ------------------------------------------------------------------------------- symbols

    def add_symbol(self, symbol: SymbolIn) -> Symbol:
        return self.get_symbol(self._insert("symbols", symbol.model_dump(mode="json")))

    def get_symbol(self, symbol_id: int) -> Symbol:
        return Symbol.model_validate(self._get("symbols", symbol_id))

    # --------------------------------------------------------------------------------- edges

    def add_edge(self, edge: EdgeIn) -> Edge:
        return self.get_edge(self._insert("edges", edge.model_dump(mode="json")))

    def get_edge(self, edge_id: int) -> Edge:
        return Edge.model_validate(self._get("edges", edge_id))

    def list_edges(self, revision_id: int, edge_type: EdgeType | None = None) -> list[Edge]:
        if edge_type is None:
            rows = self.conn.execute(
                "SELECT * FROM edges WHERE revision_id = ? ORDER BY id", (revision_id,)
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM edges WHERE revision_id = ? AND edge_type = ? ORDER BY id",
                (revision_id, edge_type.value),
            ).fetchall()
        return [Edge.model_validate(dict(r)) for r in rows]

    # -------------------------------------------------------------------------------- chunks

    def add_chunk(self, chunk: ChunkIn) -> Chunk:
        return self.get_chunk(self._insert("chunks", chunk.model_dump(mode="json")))

    def get_chunk(self, chunk_id: int) -> Chunk:
        return Chunk.model_validate(self._get("chunks", chunk_id))

    # ---------------------------------------------------------------------------------- jobs

    def add_job(self, job: JobIn) -> Job:
        values = job.model_dump(mode="json", exclude={"warnings"})
        values["warnings_json"] = json.dumps(job.warnings)
        return self.get_job(self._insert("jobs", values))

    def get_job(self, job_id: int) -> Job:
        data = self._get("jobs", job_id)
        data["warnings"] = json.loads(data.pop("warnings_json"))
        return Job.model_validate(data)

    def update_job(
        self,
        job_id: int,
        *,
        stage: str | None = None,
        progress: float | None = None,
        status: JobStatus | None = None,
        warnings: list[str] | None = None,
        error: str | None = None,
    ) -> Job:
        current = self.get_job(job_id)
        updated = JobIn.model_validate(
            {
                "revision_id": current.revision_id,
                "stage": current.stage if stage is None else stage,
                "progress": current.progress if progress is None else progress,
                "status": current.status if status is None else status,
                "warnings": current.warnings if warnings is None else warnings,
                "error": current.error if error is None else error,
            }
        )
        with _integrity(), self.conn:
            self.conn.execute(
                "UPDATE jobs SET stage = ?, progress = ?, status = ?, warnings_json = ?,"
                " error = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                (
                    updated.stage,
                    updated.progress,
                    updated.status.value,
                    json.dumps(updated.warnings),
                    updated.error,
                    job_id,
                ),
            )
        return self.get_job(job_id)
