"""Pre-index curated demo repositories into static JSON for offline frontend demo mode (step 42).

Every exported artifact is explicitly labeled as ``measured`` (computed deterministically by
Plumbline's parser, resolver, graph engine, impact analyzer, verifier, or eval suite) or
``illustrative`` (pre-scripted example Q&A narratives verified by ClaimVerifier).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi.testclient import TestClient

from plumbline.api import create_app
from plumbline.api.rate_limit import InMemoryRateLimiter
from plumbline.db.connection import apply_migrations, connect
from plumbline.db.models import FileIn, RepositoryIn, RevisionIn, RevisionStatus
from plumbline.db.store import Store
from plumbline.ingest import collect_revision_edges, persist_parsed_revision
from plumbline.ingest.scanner import ScanLimits, scan_snapshot
from plumbline.llm import LLMResponse, MockLLMProvider, ToolCallRequest
from plumbline.parser import ParserRegistry, PythonTreeSitterParser, parse_snapshot
from plumbline.security.secrets import redact

DemoLabel = Literal["measured", "illustrative"]


@dataclass(frozen=True, slots=True)
class DemoRepoSpec:
    repo_id: str
    display_name: str
    canonical_url: str
    commit_sha: str
    fixture_dir: Path
    description: str


@dataclass(frozen=True, slots=True)
class DemoExportSummary:
    output_dir: Path
    repo_ids: tuple[str, ...]
    files_written: int


def _index_fixture_revision(store: Store, spec: DemoRepoSpec) -> int:
    repo = store.add_repository(
        RepositoryIn(
            canonical_url=spec.canonical_url,
            display_name=spec.display_name,
        )
    )
    rev = store.add_revision(
        RevisionIn(
            repository_id=repo.id,
            commit_sha=spec.commit_sha,
            parser_version="0.6.0",
            config_hash=f"demo-{spec.repo_id}",
        )
    )
    report = scan_snapshot(spec.fixture_dir, ScanLimits())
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
    registry = ParserRegistry([PythonTreeSitterParser()])
    results, coverage = parse_snapshot(spec.fixture_dir, report.allowed, registry)
    edges = collect_revision_edges(results)
    store.update_file_parse_statuses(rev.id, {r.path: r.parse_status for r in results})
    store.set_revision_parser_coverage(rev.id, coverage)
    persist_parsed_revision(store, rev.id, spec.fixture_dir, report.allowed, results, edges)
    store.set_revision_status(rev.id, RevisionStatus.READY)
    return rev.id


def _build_scripted_answers(
    store: Store,
    rev_id: int,
    spec: DemoRepoSpec,
) -> list[dict[str, Any]]:
    """Run real InvestigatorAgent + ClaimVerifier on scripted walkthrough questions.

    The narrative text is labeled ``illustrative`` (pre-scripted without a live LLM), while the
    tool trace and ClaimVerifier status badges are ``measured`` against the real indexed revision.
    """
    if spec.repo_id == "py_basic":
        scripted_cases: list[tuple[str, list[LLMResponse]]] = [
            (
                "How does AuthService.login authenticate and normalize usernames?",
                [
                    LLMResponse(
                        content=None,
                        tool_calls=(
                            ToolCallRequest(
                                id="s1",
                                name="search_symbol",
                                arguments={"query": "AuthService.login"},
                            ),
                            ToolCallRequest(
                                id="s2",
                                name="read_span",
                                arguments={"path": "pkg/service.py", "start": 12, "end": 19},
                            ),
                        ),
                    ),
                    LLMResponse(
                        content=json.dumps(
                            {
                                "answer_summary": (
                                    "AuthService.login normalizes the incoming username via "
                                    "normalize() before checking credentials."
                                ),
                                "claims": [
                                    {
                                        "id": "c1",
                                        "text": (
                                            "AuthService.login invokes normalize on the username "
                                            "in pkg/service.py."
                                        ),
                                        "kind": "fact",
                                        "citations": [
                                            {
                                                "revision": spec.commit_sha,
                                                "path": "pkg/service.py",
                                                "start_line": 12,
                                                "end_line": 19,
                                                "symbol": "pkg.service.AuthService.login",
                                            }
                                        ],
                                        "identifiers": ["AuthService.login", "normalize"],
                                        "edge_claims": [
                                            {
                                                "source": "pkg.service.AuthService.login",
                                                "target": "pkg.service.AuthService.login.normalize",
                                                "edge_type": "CALLS",
                                            }
                                        ],
                                    },
                                    {
                                        "id": "c2",
                                        "text": (
                                            "Example unverified claim: AuthService.login writes "
                                            "audit records to RedisCache."
                                        ),
                                        "kind": "fact",
                                        "citations": [
                                            {
                                                "revision": spec.commit_sha,
                                                "path": "pkg/redis_cache.py",
                                                "start_line": 1,
                                                "end_line": 5,
                                                "symbol": None,
                                            }
                                        ],
                                        "identifiers": ["RedisCache"],
                                        "edge_claims": [],
                                    },
                                ],
                                "searched": ["AuthService.login", "normalize"],
                            }
                        )
                    ),
                ],
            ),
        ]
    else:
        scripted_cases = [
            (
                "Which modules form an import cycle in this revision?",
                [
                    LLMResponse(
                        content=None,
                        tool_calls=(
                            ToolCallRequest(
                                id="s1",
                                name="search_symbol",
                                arguments={"query": "pkg.alpha"},
                            ),
                        ),
                    ),
                    LLMResponse(
                        content=json.dumps(
                            {
                                "answer_summary": (
                                    "Modules pkg.alpha and pkg.beta import each other, forming a "
                                    "strongly connected import cycle."
                                ),
                                "claims": [
                                    {
                                        "id": "c1",
                                        "text": "pkg/alpha.py imports from pkg/beta.py.",
                                        "kind": "fact",
                                        "citations": [
                                            {
                                                "revision": spec.commit_sha,
                                                "path": "pkg/alpha.py",
                                                "start_line": 1,
                                                "end_line": 5,
                                                "symbol": None,
                                            }
                                        ],
                                        "identifiers": [],
                                        "edge_claims": [],
                                    }
                                ],
                                "searched": ["pkg.alpha", "pkg.beta"],
                            }
                        )
                    ),
                ],
            ),
        ]

    def _resolve_fixture_root(_rid: int) -> Path:
        return spec.fixture_dir

    answers_out: list[dict[str, Any]] = []
    for question, responses in scripted_cases:
        mock = MockLLMProvider(responses)
        app = create_app(
            store=store,
            llm_provider=mock,
            ask_rate_limiter=InMemoryRateLimiter(max_requests=50, window_seconds=60.0),
            snapshot_root_resolver=_resolve_fixture_root,
        )
        client = TestClient(app)
        resp = client.post(f"/api/revisions/{rev_id}/ask", json={"question": question})
        resp.raise_for_status()
        payload = resp.json()
        answers_out.append(
            {
                "demo_label": "illustrative",
                "verifier_label": "measured",
                "demo_note": (
                    "Illustrative walkthrough answer (scripted without a live LLM); tool trace "
                    "and ClaimVerifier status badges are measured against the real indexed SHA."
                ),
                "response": payload,
            }
        )
    return answers_out


def _export_files_map(store: Store, rev_id: int, root: Path) -> dict[str, Any]:
    files_map: dict[str, Any] = {}
    for f in store.list_files(rev_id):
        if f.skip_reason is not None:
            continue
        candidate = (root / f.path).resolve()
        if not candidate.is_file():
            continue
        raw = candidate.read_bytes().decode("utf-8", errors="replace")
        redacted_lines = redact(raw).splitlines()
        files_map[f.path] = {
            "language": f.language,
            "total_lines": len(redacted_lines),
            "lines": redacted_lines,
        }
    return files_map


def _load_eval_summary(eval_results_dir: Path) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "demo_label": "measured",
        "note": (
            "Measured offline evaluation artifacts copied from eval/results/. "
            "See individual entries for sample sizes and caveats."
        ),
        "retrieval_ablation": None,
        "answer_eval": None,
        "impact_validation": None,
    }

    ablation_path = eval_results_dir / "ablation_dev.json"
    if ablation_path.is_file():
        summary["retrieval_ablation"] = {
            "demo_label": "measured",
            "source": "eval/results/ablation_dev.json",
            "data": json.loads(ablation_path.read_text(encoding="utf-8")),
        }

    answers_path = eval_results_dir / "answers.json"
    if answers_path.is_file():
        raw_ans = json.loads(answers_path.read_text(encoding="utf-8"))
        summary["answer_eval"] = {
            "demo_label": "measured",
            "source": "eval/results/answers.json",
            "is_mock_baseline": bool(raw_ans.get("is_mock_baseline", False)),
            "provider": raw_ans.get("provider"),
            "question_count": raw_ans.get("question_count"),
            "metrics": raw_ans.get("metrics"),
            "human_review_status": raw_ans.get("human_review_status"),
        }

    impact_path = eval_results_dir / "impact.json"
    if impact_path.is_file():
        raw_imp = json.loads(impact_path.read_text(encoding="utf-8"))
        summary["impact_validation"] = {
            "demo_label": "measured",
            "source": "eval/results/impact.json",
            "repo": raw_imp.get("repo"),
            "commit_sha": raw_imp.get("commit_sha"),
            "evaluated_commits": raw_imp.get("evaluated_commits"),
            "caveat": raw_imp.get("caveat"),
            "tiers": raw_imp.get("tiers"),
        }

    return summary


def export_demo_bundle(
    repo_root: Path,
    output_dir: Path,
    *,
    specs: list[DemoRepoSpec] | None = None,
) -> DemoExportSummary:
    """Pre-index demo repos and write static JSON bundle for frontend demo mode."""
    fixtures_dir = repo_root / "fixtures"
    chosen = specs or [
        DemoRepoSpec(
            repo_id="py_basic",
            display_name="demo/py-basic",
            canonical_url="https://github.com/plumbline-demo/py-basic",
            commit_sha="1" * 40,
            fixture_dir=fixtures_dir / "py_basic",
            description=(
                "Compact Python authentication service showcasing verified claims, "
                "collapsed unverified claims, call edges, and tiered impact."
            ),
        ),
        DemoRepoSpec(
            repo_id="py_cycle",
            display_name="demo/py-cycle",
            canonical_url="https://github.com/plumbline-demo/py-cycle",
            commit_sha="2" * 40,
            fixture_dir=fixtures_dir / "py_cycle",
            description=(
                "Python package with an intentional import cycle showcasing Architecture "
                "Health SCC detection and cycle-safe impact traversal."
            ),
        ),
    ]

    output_dir.mkdir(parents=True, exist_ok=True)
    files_written = 0

    def _write_json(path: Path, payload: Any) -> None:
        nonlocal files_written
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        files_written += 1

    conn = connect(":memory:")
    apply_migrations(conn)
    store = Store(conn)

    manifest_repos: list[dict[str, Any]] = []

    for spec in chosen:
        rev_id = _index_fixture_revision(store, spec)

        def _resolve_root(_rid: int, root: Path = spec.fixture_dir) -> Path:
            return root

        app = create_app(
            store=store,
            snapshot_root_resolver=_resolve_root,
        )
        client = TestClient(app)

        overview = client.get(f"/api/revisions/{rev_id}/overview")
        overview.raise_for_status()
        overview_data = overview.json()

        health = client.get(f"/api/revisions/{rev_id}/health")
        health.raise_for_status()
        health_data = health.json()

        repo_out = output_dir / spec.repo_id
        _write_json(
            repo_out / "overview.json",
            {"demo_label": "measured", "data": overview_data},
        )
        _write_json(
            repo_out / "health.json",
            {"demo_label": "measured", "data": health_data},
        )

        for lvl in ("file", "module", "symbol"):
            g_resp = client.get(
                f"/api/revisions/{rev_id}/graph",
                params={"level": lvl, "max_nodes": 400},
            )
            g_resp.raise_for_status()
            _write_json(
                repo_out / f"graph-{lvl}.json",
                {"demo_label": "measured", "data": g_resp.json()},
            )

        files_map = _export_files_map(store, rev_id, spec.fixture_dir)
        _write_json(
            repo_out / "files.json",
            {
                "demo_label": "measured",
                "revision_id": rev_id,
                "commit_sha": spec.commit_sha,
                "files": files_map,
            },
        )

        # Precompute tiered impact for each module path + top symbols
        impacts: list[dict[str, Any]] = []
        for mod in overview_data.get("modules", [])[:6]:
            imp_resp = client.post(
                f"/api/revisions/{rev_id}/impact",
                json={"path": mod["path"], "depth": 2},
            )
            if imp_resp.status_code == 200:
                impacts.append({"demo_label": "measured", "data": imp_resp.json()})

        for sym in store.list_symbols(rev_id)[:6]:
            imp_resp = client.post(
                f"/api/revisions/{rev_id}/impact",
                json={"symbol": sym.qualified_name, "depth": 2},
            )
            if imp_resp.status_code == 200:
                impacts.append({"demo_label": "measured", "data": imp_resp.json()})

        _write_json(repo_out / "impacts.json", {"demo_label": "measured", "items": impacts})

        answers = _build_scripted_answers(store, rev_id, spec)
        _write_json(repo_out / "answers.json", {"items": answers})

        manifest_repos.append(
            {
                "id": spec.repo_id,
                "revision_id": rev_id,
                "display_name": spec.display_name,
                "canonical_url": spec.canonical_url,
                "commit_sha": spec.commit_sha,
                "description": spec.description,
                "demo_label": "measured",
                "example_questions": [a["response"]["question"] for a in answers],
                "example_impact_targets": [
                    {
                        "target_type": it["data"]["target_type"],
                        "target": it["data"]["target"],
                    }
                    for it in impacts[:4]
                ],
            }
        )

    eval_summary = _load_eval_summary(repo_root / "eval" / "results")
    _write_json(output_dir / "eval.json", eval_summary)

    manifest = {
        "version": "1",
        "generated_at": datetime.now(UTC).isoformat(),
        "labels": {
            "measured": (
                "Computed deterministically by Plumbline's parser, resolver, graph engine, "
                "impact analyzer, ClaimVerifier, or offline eval suite."
            ),
            "illustrative": (
                "Pre-scripted example Q&A narrative for offline walkthroughs without a live LLM "
                "(still checked by the real ClaimVerifier)."
            ),
        },
        "repos": manifest_repos,
    }
    _write_json(output_dir / "manifest.json", manifest)

    return DemoExportSummary(
        output_dir=output_dir,
        repo_ids=tuple(spec.repo_id for spec in chosen),
        files_written=files_written,
    )
