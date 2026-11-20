from __future__ import annotations

import pytest

from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    EdgeIn,
    EdgeOrigin,
    EdgeType,
    FileIn,
    RepositoryIn,
    ResolutionMethod,
    RevisionIn,
    SymbolIn,
    SymbolKind,
)
from plumbline.db.store import ConstraintViolationError, NotFoundError, Store


@pytest.fixture
def store() -> Store:
    conn = connect(":memory:")
    apply_migrations(conn)
    return Store(conn)


def test_migrations_apply_idempotently() -> None:
    conn = connect(":memory:")
    first = apply_migrations(conn)
    assert "0001_initial" in first
    second = apply_migrations(conn)
    assert second == []


def test_duplicate_path_rejected(store: Store) -> None:
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/repo", display_name="repo")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="a" * 40,
            parser_version="1.0",
            config_hash="h1",
        )
    )
    store.add_file(FileIn(revision_id=rev.id, path="src/main.py", size_bytes=100))
    with pytest.raises(ConstraintViolationError):
        store.add_file(FileIn(revision_id=rev.id, path="src/main.py", size_bytes=200))


def test_dangling_foreign_key_rejected(store: Store) -> None:
    with pytest.raises(ConstraintViolationError):
        store.add_revision(
            RevisionIn(
                repository_id=9999,
                commit_sha="a" * 40,
                parser_version="1.0",
                config_hash="h1",
            )
        )


def test_duplicate_revision_rejected(store: Store) -> None:
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/repo", display_name="repo")
    )
    store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="a" * 40,
            parser_version="1.0",
            config_hash="h1",
        )
    )
    with pytest.raises(ConstraintViolationError):
        store.add_revision(
            RevisionIn(
                repository_id=repo.id,
                commit_sha="a" * 40,
                parser_version="1.0",
                config_hash="h1",
            )
        )


def test_edge_to_missing_symbol_rejected(store: Store) -> None:
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/repo", display_name="repo")
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="a" * 40,
            parser_version="1.0",
            config_hash="h1",
        )
    )
    file = store.add_file(FileIn(revision_id=rev.id, path="src/app.py", size_bytes=50))
    sym = store.add_symbol(
        SymbolIn(
            file_id=file.id,
            name="run",
            qualified_name="src.app.run",
            kind=SymbolKind.FUNCTION,
            start_line=1,
            end_line=5,
        )
    )

    with pytest.raises(ConstraintViolationError):
        store.add_edge(
            EdgeIn(
                revision_id=rev.id,
                source_id=sym.id,
                target_id=99999,
                edge_type=EdgeType.CALLS,
                origin=EdgeOrigin.RESOLVER,
                resolution_method=ResolutionMethod.LOCAL_SCOPE,
                confidence=1.0,
            )
        )


def test_calls_edge_requires_resolver_and_valid_method() -> None:
    with pytest.raises(ValueError, match="CALLS edges need origin=resolver"):
        EdgeIn(
            revision_id=1,
            source_id=1,
            target_id=2,
            edge_type=EdgeType.CALLS,
            origin=EdgeOrigin.PARSER,
            resolution_method=ResolutionMethod.LOCAL_SCOPE,
            confidence=1.0,
        )

    with pytest.raises(ValueError, match="CALLS edges need origin=resolver"):
        EdgeIn(
            revision_id=1,
            source_id=1,
            target_id=2,
            edge_type=EdgeType.CALLS,
            origin=EdgeOrigin.RESOLVER,
            resolution_method=ResolutionMethod.TEXTUAL,
            confidence=0.5,
        )


def test_edge_cross_revision_rejected_by_trigger(store: Store) -> None:
    repo = store.add_repository(
        RepositoryIn(canonical_url="https://github.com/owner/repo", display_name="repo")
    )
    rev1 = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="a" * 40,
            parser_version="1.0",
            config_hash="h1",
        )
    )
    rev2 = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha="b" * 40,
            parser_version="1.0",
            config_hash="h1",
        )
    )
    f1 = store.add_file(FileIn(revision_id=rev1.id, path="a.py", size_bytes=10))
    f2 = store.add_file(FileIn(revision_id=rev2.id, path="b.py", size_bytes=10))

    s1 = store.add_symbol(
        SymbolIn(
            file_id=f1.id,
            name="s1",
            qualified_name="a.s1",
            kind=SymbolKind.FUNCTION,
            start_line=1,
            end_line=2,
        )
    )
    s2 = store.add_symbol(
        SymbolIn(
            file_id=f2.id,
            name="s2",
            qualified_name="b.s2",
            kind=SymbolKind.FUNCTION,
            start_line=1,
            end_line=2,
        )
    )

    with pytest.raises(ConstraintViolationError, match="belong to the edge revision"):
        store.add_edge(
            EdgeIn(
                revision_id=rev1.id,
                source_id=s1.id,
                target_id=s2.id,
                edge_type=EdgeType.CALLS,
                origin=EdgeOrigin.RESOLVER,
                resolution_method=ResolutionMethod.LOCAL_SCOPE,
                confidence=1.0,
            )
        )


def test_not_found_lookups(store: Store) -> None:
    with pytest.raises(NotFoundError):
        store.get_repository(999)
    with pytest.raises(NotFoundError):
        store.get_revision(999)
    with pytest.raises(NotFoundError):
        store.get_file(999)
    with pytest.raises(NotFoundError):
        store.get_symbol(999)
    with pytest.raises(NotFoundError):
        store.get_edge(999)
    with pytest.raises(NotFoundError):
        store.get_chunk(999)
    with pytest.raises(NotFoundError):
        store.get_job(999)
