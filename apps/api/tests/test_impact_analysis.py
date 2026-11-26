"""Tests for tiered impact analysis engine and POST /api/revisions/{id}/impact (step 35)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from plumbline.api.app import create_app
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import (
    EdgeIn,
    EdgeOrigin,
    EdgeType,
    FileIn,
    RepositoryIn,
    ResolutionMethod,
    RevisionIn,
)
from plumbline.db.store import Store
from plumbline.graph import (
    CoChangeEdge,
    ImpactTier,
    analyze_impact,
    persist_history_edges,
)
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot

_COMMIT_SHA = "c" * 40


def _build_signature_change_fixture(tmp_path: Path) -> tuple[Store, int]:
    """Build a multi-file fixture exercising all 5 impact tiers."""
    repo = tmp_path / "billing_repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")

    # Target module with function compute_total (signature change target) and base class BillingBase
    (repo / "pkg" / "billing.py").write_text(
        '"""Core billing calculations."""\n\n'
        "class BillingBase:\n"
        "    def rate(self) -> float:\n"
        "        return 1.0\n\n"
        "def compute_total(amount: float) -> float:\n"
        "    return amount * 1.1\n",
        encoding="utf-8",
    )

    # Direct caller (depth 1) + imports pkg.billing
    (repo / "pkg" / "checkout.py").write_text(
        "from pkg.billing import compute_total\n\n"
        "def process_order(amount: float) -> float:\n"
        "    return compute_total(amount)\n",
        encoding="utf-8",
    )

    # Transitive caller (depth 2): calls process_order -> compute_total
    (repo / "pkg" / "api.py").write_text(
        "from pkg.checkout import process_order\n\n"
        "def create_order(amount: float) -> float:\n"
        "    return process_order(amount)\n",
        encoding="utf-8",
    )

    # Module that imports pkg.billing without calling compute_total
    (repo / "pkg" / "reports.py").write_text(
        "import pkg.billing\n\ndef report_header() -> str:\n    return 'billing'\n",
        encoding="utf-8",
    )

    # Subclass extending BillingBase (type relation tier)
    (repo / "pkg" / "enterprise.py").write_text(
        "from pkg.billing import BillingBase\n\n"
        "class EnterpriseBilling(BillingBase):\n"
        "    def rate(self) -> float:\n"
        "        return 0.85\n",
        encoding="utf-8",
    )

    # Module with a heuristic reference + a separate file with only historical co-change
    (repo / "pkg" / "legacy_bridge.py").write_text(
        "def legacy_dispatch() -> str:\n    return 'compute_total'\n",
        encoding="utf-8",
    )
    (repo / "pkg" / "docs_sync.py").write_text(
        "def sync_pricing_docs() -> None:\n    return None\n",
        encoding="utf-8",
    )

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    scan = scan_snapshot(repo, ScanLimits())
    registry = ParserRegistry([PythonTreeSitterParser()])
    parse_results, coverage = parse_snapshot(repo, scan.allowed, registry)

    repo_row = store.add_repository(
        RepositoryIn(
            canonical_url="https://github.com/example/billing_repo",
            display_name="billing_repo",
        )
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo_row.id,
            commit_sha=_COMMIT_SHA,
            parser_version="0.7.0",
            config_hash="impact-test",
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
            for af in scan.allowed
        ],
    )
    edges = collect_revision_edges(parse_results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in parse_results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, repo, scan.allowed, parse_results, edges)

    # Add an explicit heuristic textual REFERENCES edge from legacy_dispatch -> compute_total
    syms_by_qname = {s.qualified_name: s for s in store.list_symbols(rev.id)}
    files_by_path = {f.path: f for f in store.list_files(rev.id)}
    store.add_edge(
        EdgeIn(
            revision_id=rev.id,
            source_id=syms_by_qname["pkg.legacy_bridge.legacy_dispatch"].id,
            target_id=syms_by_qname["pkg.billing.compute_total"].id,
            edge_type=EdgeType.REFERENCES,
            origin=EdgeOrigin.HEURISTIC,
            resolution_method=ResolutionMethod.TEXTUAL,
            confidence=0.35,
            evidence_file_id=files_by_path["pkg/legacy_bridge.py"].id,
            evidence_start=2,
            evidence_end=2,
        )
    )

    # Persist historical CO_CHANGES_WITH edge between pkg/billing.py and pkg/docs_sync.py
    persist_history_edges(
        store,
        rev.id,
        [
            CoChangeEdge(
                source_path="pkg/billing.py",
                target_path="pkg/docs_sync.py",
                support=4,
                source_commits=5,
                confidence=0.8,
            ),
            CoChangeEdge(
                source_path="pkg/docs_sync.py",
                target_path="pkg/billing.py",
                support=4,
                source_commits=4,
                confidence=1.0,
            ),
        ],
    )
    return store, rev.id


def test_signature_change_scenario_all_five_tiers_strictly_separated(tmp_path: Path) -> None:
    """Changing pkg.billing.compute_total (and pkg/billing.py) populates separate tiers cleanly."""
    store, rev_id = _build_signature_change_fixture(tmp_path)
    try:
        # 1. Function signature change at depth 2
        fn_report = analyze_impact(
            store,
            rev_id,
            qualified_name="pkg.billing.compute_total",
            max_depth=2,
        )
        assert fn_report.target_type == "symbol"
        assert fn_report.commit_sha == _COMMIT_SHA

        direct = fn_report.tiers[ImpactTier.DIRECT_REFERENCE].items
        direct_syms = {it.symbol: it for it in direct}
        assert "pkg.checkout.process_order" in direct_syms
        assert direct_syms["pkg.checkout.process_order"].depth == 1
        assert direct_syms["pkg.checkout.process_order"].edge_type is EdgeType.CALLS
        assert direct_syms["pkg.checkout.process_order"].origin is EdgeOrigin.RESOLVER
        assert direct_syms["pkg.checkout.process_order"].confidence > 0.0
        assert "pkg.api.create_order" in direct_syms
        assert direct_syms["pkg.api.create_order"].depth == 2

        imports = fn_report.tiers[ImpactTier.IMPORT_DEPENDENCY].items
        import_paths = {it.path for it in imports}
        assert "pkg/checkout.py" in import_paths
        assert "pkg/reports.py" in import_paths
        assert all(it.edge_type is EdgeType.IMPORTS for it in imports)

        heuristic = fn_report.tiers[ImpactTier.HEURISTIC_REFERENCE].items
        assert len(heuristic) == 1
        assert heuristic[0].symbol == "pkg.legacy_bridge.legacy_dispatch"
        assert heuristic[0].edge_type is EdgeType.REFERENCES
        assert heuristic[0].origin is EdgeOrigin.HEURISTIC
        assert heuristic[0].confidence == 0.35

        co_change = fn_report.tiers[ImpactTier.HISTORICAL_CO_CHANGE].items
        assert len(co_change) == 1
        assert co_change[0].path == "pkg/docs_sync.py"
        assert co_change[0].edge_type is EdgeType.CO_CHANGES_WITH
        assert co_change[0].origin is EdgeOrigin.HISTORY
        assert co_change[0].confidence == 0.8

        # Co-change must NEVER appear in any structural tier.
        for tier, bucket in fn_report.tiers.items():
            if tier is not ImpactTier.HISTORICAL_CO_CHANGE:
                assert all(it.edge_type is not EdgeType.CO_CHANGES_WITH for it in bucket.items)
                assert all(it.origin is not EdgeOrigin.HISTORY for it in bucket.items)

        # 2. Depth 1 restricts direct_reference to direct caller only (excludes depth-2 api)
        fn_depth1 = analyze_impact(
            store,
            rev_id,
            qualified_name="pkg.billing.compute_total",
            max_depth=1,
        )
        d1_syms = {it.symbol for it in fn_depth1.tiers[ImpactTier.DIRECT_REFERENCE].items}
        assert "pkg.checkout.process_order" in d1_syms
        assert "pkg.api.create_order" not in d1_syms

        # 3. File-level impact on pkg/billing.py includes type_relation (EnterpriseBilling) too
        file_report = analyze_impact(store, rev_id, file_path="pkg/billing.py", max_depth=2)
        type_items = file_report.tiers[ImpactTier.TYPE_RELATION].items
        assert len(type_items) == 1
        assert type_items[0].symbol == "pkg.enterprise.EnterpriseBilling"
        assert type_items[0].path == "pkg/enterprise.py"
        assert type_items[0].edge_type is EdgeType.EXTENDS
        assert type_items[0].confidence > 0.0
    finally:
        store.conn.close()


def test_impact_analysis_handles_call_and_import_cycles_cleanly(tmp_path: Path) -> None:
    """Mutual cycles terminate cleanly, set cycles_encountered=True, and avoid duplicates."""
    repo = tmp_path / "cycle_repo"
    (repo / "cyc").mkdir(parents=True)
    (repo / "cyc" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "cyc" / "a.py").write_text(
        "from cyc.b import pong\n\n"
        "def ping(n: int) -> int:\n"
        "    return pong(n - 1) if n > 0 else 0\n",
        encoding="utf-8",
    )
    (repo / "cyc" / "b.py").write_text(
        "from cyc.a import ping\n\n"
        "def pong(n: int) -> int:\n"
        "    return ping(n - 1) if n > 0 else 0\n",
        encoding="utf-8",
    )

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)
    try:
        scan = scan_snapshot(repo, ScanLimits())
        registry = ParserRegistry([PythonTreeSitterParser()])
        parse_results, coverage = parse_snapshot(repo, scan.allowed, registry)

        repo_row = store.add_repository(
            RepositoryIn(canonical_url="https://github.com/example/cycle_repo", display_name="cyc")
        )
        rev = store.add_revision(
            RevisionIn(
                repository_id=repo_row.id,
                commit_sha=_COMMIT_SHA,
                parser_version="0.7.0",
                config_hash="cycle-test",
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
                for af in scan.allowed
            ],
        )
        edges = collect_revision_edges(parse_results)
        store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in parse_results})
        store.set_revision_parser_coverage(rev.id, coverage)
        persist_parsed_revision(store, rev.id, repo, scan.allowed, parse_results, edges)

        report = analyze_impact(store, rev.id, qualified_name="cyc.a.ping", max_depth=4)
        assert report.cycles_encountered is True
        direct_syms = [it.symbol for it in report.tiers[ImpactTier.DIRECT_REFERENCE].items]
        assert direct_syms == ["cyc.b.pong"]
    finally:
        store.conn.close()


def test_post_impact_endpoint_and_error_handling(tmp_path: Path) -> None:
    """POST /api/revisions/{id}/impact returns separate tiers and validates inputs."""
    store, rev_id = _build_signature_change_fixture(tmp_path)
    app = create_app(store=store)
    client = TestClient(app)
    try:
        resp = client.post(
            f"/api/revisions/{rev_id}/impact",
            json={"symbol": "pkg.billing.compute_total", "depth": 2},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["revision_id"] == rev_id
        assert body["commit_sha"] == _COMMIT_SHA
        assert body["target"] == "pkg.billing.compute_total"
        assert body["tier_counts"]["direct_reference"] == 2
        assert body["tier_counts"]["heuristic_reference"] == 1
        assert body["tier_counts"]["historical_co_change"] == 1
        assert body["historical_co_change"]["items"][0]["edge_type"] == "CO_CHANGES_WITH"
        assert body["historical_co_change"]["items"][0]["origin"] == "history"

        # Query by file path returns type_relation too
        file_resp = client.post(
            f"/api/revisions/{rev_id}/impact",
            json={"path": "pkg/billing.py", "depth": 2},
        )
        assert file_resp.status_code == 200
        assert file_resp.json()["tier_counts"]["type_relation"] == 1

        # 404 on unknown symbol and unknown revision
        assert (
            client.post(
                f"/api/revisions/{rev_id}/impact", json={"symbol": "pkg.missing.fn"}
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/revisions/99999/impact", json={"symbol": "pkg.billing.compute_total"}
            ).status_code
            == 404
        )

        # 422 on missing selector or invalid depth
        assert client.post(f"/api/revisions/{rev_id}/impact", json={"depth": 2}).status_code == 422
        assert (
            client.post(
                f"/api/revisions/{rev_id}/impact",
                json={"symbol": "pkg.billing.compute_total", "depth": 9},
            ).status_code
            == 422
        )
    finally:
        store.conn.close()
