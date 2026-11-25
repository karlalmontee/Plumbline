"""Thin repository layer over SQLite.

Each method is one small SQL statement plus model conversion. Integrity errors raised by SQLite are
re-raised as ``ConstraintViolation`` so callers never depend on ``sqlite3`` directly.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

from plumbline.db.models import (
    Chunk,
    ChunkIn,
    Edge,
    EdgeIn,
    EdgeOrigin,
    EdgeType,
    File,
    FileIn,
    Job,
    JobIn,
    JobStatus,
    ParserCoverage,
    ParseStatus,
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
        self._lock = threading.RLock()

    # ----------------------------------------------------------------------------- helpers

    def _insert(self, table: str, values: Mapping[str, object]) -> int:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        # Table and column names come from our own models, never from user input.
        sql = f"INSERT INTO {table} ({cols}) VALUES ({marks})"  # noqa: S608
        with self._lock, _integrity(), self.conn:
            cur = self.conn.execute(sql, tuple(values.values()))
        assert cur.lastrowid is not None  # noqa: S101 - sqlite always sets it on INSERT
        return cur.lastrowid

    def _get(self, table: str, row_id: int) -> dict[str, Any]:
        with self._lock:
            row = self.conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()  # noqa: S608
        return _row(row, table, row_id)

    # -------------------------------------------------------------------------- repositories

    def add_repository(self, repo: RepositoryIn) -> Repository:
        return self.get_repository(self._insert("repositories", repo.model_dump(mode="json")))

    def get_repository(self, repository_id: int) -> Repository:
        return Repository.model_validate(self._get("repositories", repository_id))

    def find_repository_by_url(self, canonical_url: str) -> Repository | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM repositories WHERE canonical_url = ?", (canonical_url,)
            ).fetchone()
        return None if row is None else Repository.model_validate(dict(row))

    # ----------------------------------------------------------------------------- revisions

    @staticmethod
    def _decode_revision(data: dict[str, Any]) -> Revision:
        raw_cov = data.pop("parser_coverage_json", None)
        data["parser_coverage"] = None if raw_cov is None else json.loads(raw_cov)
        return Revision.model_validate(data)

    def add_revision(self, rev: RevisionIn) -> Revision:
        values = rev.model_dump(mode="json", exclude={"parser_coverage"})
        values["parser_coverage_json"] = (
            None
            if rev.parser_coverage is None
            else json.dumps(rev.parser_coverage.model_dump(mode="json"))
        )
        return self.get_revision(self._insert("revisions", values))

    def get_revision(self, revision_id: int) -> Revision:
        return self._decode_revision(self._get("revisions", revision_id))

    def find_revision(self, repository_id: int, commit_sha: str, config_hash: str) -> Revision:
        found = self.find_revision_or_none(repository_id, commit_sha, config_hash)
        if found is None:
            raise NotFoundError(f"revision {(repository_id, commit_sha)!r} not found")
        return found

    def find_revision_or_none(
        self, repository_id: int, commit_sha: str, config_hash: str
    ) -> Revision | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM revisions"
                " WHERE repository_id = ? AND commit_sha = ? AND config_hash = ?",
                (repository_id, commit_sha, config_hash),
            ).fetchone()
        return None if row is None else self._decode_revision(dict(row))

    def set_revision_status(self, revision_id: int, status: RevisionStatus) -> Revision:
        with self._lock, _integrity(), self.conn:
            cur = self.conn.execute(
                "UPDATE revisions SET status = ?,"
                " indexed_at = CASE WHEN ? = 'ready'"
                "   THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now') ELSE indexed_at END"
                " WHERE id = ?",
                (status.value, status.value, revision_id),
            )
        if cur.rowcount == 0:
            raise NotFoundError(f"revisions {revision_id!r} not found")
        return self.get_revision(revision_id)

    def set_revision_parser_coverage(self, revision_id: int, coverage: ParserCoverage) -> Revision:
        payload = json.dumps(coverage.model_dump(mode="json"))
        with self._lock, _integrity(), self.conn:
            cur = self.conn.execute(
                "UPDATE revisions SET parser_coverage_json = ? WHERE id = ?",
                (payload, revision_id),
            )
        if cur.rowcount == 0:
            raise NotFoundError(f"revisions {revision_id!r} not found")
        return self.get_revision(revision_id)

    # --------------------------------------------------------------------------------- files

    def add_file(self, file: FileIn) -> File:
        return self.get_file(self._insert("files", file.model_dump(mode="json")))

    def get_file(self, file_id: int) -> File:
        return File.model_validate(self._get("files", file_id))

    def list_files(self, revision_id: int) -> list[File]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM files WHERE revision_id = ? ORDER BY path", (revision_id,)
            ).fetchall()
        return [File.model_validate(dict(r)) for r in rows]

    def save_files_atomic(self, revision_id: int, files: Sequence[FileIn]) -> None:
        """Replace all file records for ``revision_id`` in a single transaction."""
        with self._lock, _integrity(), self.conn:
            self.conn.execute("DELETE FROM files WHERE revision_id = ?", (revision_id,))
            if files:
                self.conn.executemany(
                    "INSERT INTO files"
                    " (revision_id, path, language, size_bytes, content_hash,"
                    "  parse_status, skip_reason)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            f.revision_id,
                            f.path,
                            f.language,
                            f.size_bytes,
                            f.content_hash,
                            None if f.parse_status is None else f.parse_status.value,
                            f.skip_reason,
                        )
                        for f in files
                    ],
                )

    def update_file_parse_statuses(
        self, revision_id: int, statuses: Mapping[str, ParseStatus]
    ) -> None:
        """Persist per-file parse_status values for ``revision_id`` in one transaction."""
        if not statuses:
            return
        with self._lock, _integrity(), self.conn:
            self.conn.executemany(
                "UPDATE files SET parse_status = ? WHERE revision_id = ? AND path = ?",
                [(status.value, revision_id, path) for path, status in statuses.items()],
            )

    # ------------------------------------------------------------------------------- symbols

    def add_symbol(self, symbol: SymbolIn) -> Symbol:
        return self.get_symbol(self._insert("symbols", symbol.model_dump(mode="json")))

    def get_symbol(self, symbol_id: int) -> Symbol:
        return Symbol.model_validate(self._get("symbols", symbol_id))

    def list_symbols(self, revision_id: int) -> list[Symbol]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT s.* FROM symbols s"
                " JOIN files f ON f.id = s.file_id"
                " WHERE f.revision_id = ?"
                " ORDER BY s.id",
                (revision_id,),
            ).fetchall()
        return [Symbol.model_validate(dict(r)) for r in rows]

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

    def replace_history_edges(self, revision_id: int, edges: Sequence[EdgeIn]) -> list[Edge]:
        """Atomically replace only ``CO_CHANGES_WITH`` (``origin=history``) edges for a revision.

        Structural edges are never touched.
        """
        for e in edges:
            if (
                e.revision_id != revision_id
                or e.edge_type is not EdgeType.CO_CHANGES_WITH
                or e.origin is not EdgeOrigin.HISTORY
            ):
                raise ValueError(
                    "replace_history_edges only accepts CO_CHANGES_WITH edges with origin=history"
                )
        with self._lock, _integrity(), self.conn:
            self.conn.execute(
                "DELETE FROM edges WHERE revision_id = ? AND edge_type = ?",
                (revision_id, EdgeType.CO_CHANGES_WITH.value),
            )
            if edges:
                self.conn.executemany(
                    "INSERT INTO edges"
                    " (revision_id, source_id, target_id, edge_type, origin,"
                    "  resolution_method, confidence, evidence_file_id,"
                    "  evidence_start, evidence_end)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            e.revision_id,
                            e.source_id,
                            e.target_id,
                            e.edge_type.value,
                            e.origin.value,
                            None if e.resolution_method is None else e.resolution_method.value,
                            e.confidence,
                            e.evidence_file_id,
                            e.evidence_start,
                            e.evidence_end,
                        )
                        for e in edges
                    ],
                )
        return self.list_edges(revision_id, EdgeType.CO_CHANGES_WITH)

    # -------------------------------------------------------------------------------- chunks

    def add_chunk(self, chunk: ChunkIn) -> Chunk:
        return self.get_chunk(self._insert("chunks", chunk.model_dump(mode="json")))

    def get_chunk(self, chunk_id: int) -> Chunk:
        return Chunk.model_validate(self._get("chunks", chunk_id))

    def list_chunks(self, revision_id: int) -> list[Chunk]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT c.* FROM chunks c"
                " JOIN files f ON f.id = c.file_id"
                " WHERE f.revision_id = ?"
                " ORDER BY c.id",
                (revision_id,),
            ).fetchall()
        return [Chunk.model_validate(dict(r)) for r in rows]

    # ---------------------------------------------------------------------------------- jobs

    def add_job(self, job: JobIn) -> Job:
        values = job.model_dump(mode="json", exclude={"warnings"})
        values["warnings_json"] = json.dumps(job.warnings)
        return self.get_job(self._insert("jobs", values))

    def get_job(self, job_id: int) -> Job:
        data = self._get("jobs", job_id)
        data["warnings"] = json.loads(data.pop("warnings_json"))
        return Job.model_validate(data)

    def find_latest_job(self, revision_id: int) -> Job | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM jobs WHERE revision_id = ? ORDER BY id DESC LIMIT 1",
                (revision_id,),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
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
        with self._lock:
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

    # ---------------------------------------------------------------------- retrieval traces

    def save_retrieval_trace(
        self,
        revision_id: int,
        query: str,
        trace_payload: Mapping[str, Any],
    ) -> int:
        """Persist a JSON retrieval trace for ``revision_id`` and return its row ID."""
        return self._insert(
            "retrieval_traces",
            {
                "revision_id": revision_id,
                "query": query,
                "trace_json": json.dumps(trace_payload),
            },
        )

    def list_retrieval_traces(self, revision_id: int) -> list[dict[str, Any]]:
        """Return persisted retrieval traces for ``revision_id`` (newest first)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, revision_id, query, trace_json, created_at"
                " FROM retrieval_traces"
                " WHERE revision_id = ?"
                " ORDER BY id DESC",
                (revision_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": int(r["id"]),
                    "revision_id": int(r["revision_id"]),
                    "query": str(r["query"]),
                    "trace": json.loads(str(r["trace_json"])),
                    "created_at": str(r["created_at"]),
                }
            )
        return out

    # --------------------------------------------------------------------------- tool_calls

    def add_tool_call(
        self,
        investigation_id: str,
        revision_id: int,
        step_index: int,
        tool_name: str,
        arguments: Mapping[str, Any],
        summary: str,
        latency_ms: float,
    ) -> int:
        """Persist one investigator tool-call step and return its row ID."""
        return self._insert(
            "tool_calls",
            {
                "investigation_id": investigation_id,
                "revision_id": revision_id,
                "step_index": step_index,
                "tool_name": tool_name,
                "arguments_json": json.dumps(dict(arguments), sort_keys=True),
                "summary": summary,
                "latency_ms": max(0.0, float(latency_ms)),
            },
        )

    def list_tool_calls(self, investigation_id: str) -> list[dict[str, Any]]:
        """Return persisted tool-call steps for ``investigation_id`` in step order."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, investigation_id, revision_id, step_index, tool_name,"
                "       arguments_json, summary, latency_ms, created_at"
                " FROM tool_calls"
                " WHERE investigation_id = ?"
                " ORDER BY step_index ASC, id ASC",
                (investigation_id,),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "investigation_id": str(r["investigation_id"]),
                "revision_id": int(r["revision_id"]),
                "step_index": int(r["step_index"]),
                "tool_name": str(r["tool_name"]),
                "arguments": json.loads(str(r["arguments_json"])),
                "summary": str(r["summary"]),
                "latency_ms": float(r["latency_ms"]),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------------- answer_cache

    def get_cached_answer(
        self,
        commit_sha: str,
        question_norm: str,
        model_name: str,
        config_hash: str,
    ) -> dict[str, Any] | None:
        """Return a cached verified answer payload or ``None`` on cache miss."""
        with self._lock:
            row = self.conn.execute(
                "SELECT response_json FROM answer_cache"
                " WHERE commit_sha = ? AND question_norm = ?"
                "   AND model_name = ? AND config_hash = ?",
                (commit_sha, question_norm, model_name, config_hash),
            ).fetchone()
        if row is None:
            return None
        parsed: dict[str, Any] = json.loads(str(row["response_json"]))
        return parsed

    def put_cached_answer(
        self,
        commit_sha: str,
        question_norm: str,
        model_name: str,
        config_hash: str,
        response_payload: Mapping[str, Any],
    ) -> None:
        """Store or replace a cached verified answer payload."""
        serialized = json.dumps(dict(response_payload))
        with self._lock, _integrity(), self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO answer_cache"
                " (commit_sha, question_norm, model_name, config_hash, response_json)"
                " VALUES (?, ?, ?, ?, ?)",
                (commit_sha, question_norm, model_name, config_hash, serialized),
            )
