"""Unit tests for the Step 33 answer-quality evaluation harness and CLI."""

from __future__ import annotations

import json
from pathlib import Path

from plumbline.cli import main as cli_main
from plumbline.eval.answers import (
    evaluate_answers,
    format_human_rubric_sheet,
    write_answer_eval_outputs,
)
from plumbline.eval.schema import BenchmarkDataset, BenchmarkQuestion, CitationSpan
from plumbline.llm.claims import Claim, ClaimCitation, ClaimKind, StructuredAnswer
from plumbline.llm.provider import LLMResponse, MockLLMProvider

_COMMIT_SHA = "a" * 40


def _build_fixture_repo(tmp_path: Path) -> tuple[Path, BenchmarkDataset]:
    repo = tmp_path / "mini_repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "pkg" / "router.py").write_text(
        '"""Simple router module."""\n\n'
        "def register_route(path: str, handler: str) -> dict[str, str]:\n"
        '    """Register a route mapping."""\n'
        '    return {"path": path, "handler": handler}\n\n'
        "def dispatch_request(path: str) -> str:\n"
        '    """Dispatch a request to its handler."""\n'
        '    return f"handled:{path}"\n',
        encoding="utf-8",
    )

    dataset = BenchmarkDataset(
        repo_name="mini_repo",
        canonical_url="https://github.com/example/mini_repo",
        commit_sha=_COMMIT_SHA,
        questions=[
            BenchmarkQuestion(
                id="mini-test-01",
                split="test",
                answerable=True,
                category="routing",
                question="How does register_route store a route mapping?",
                expected_files=["pkg/router.py"],
                expected_symbols=["pkg.router.register_route"],
                required_citation_spans=[
                    CitationSpan(path="pkg/router.py", start_line=3, end_line=5)
                ],
            ),
            BenchmarkQuestion(
                id="mini-test-02",
                split="test",
                answerable=True,
                category="dispatch",
                question="How does dispatch_request handle an incoming path?",
                expected_files=["pkg/router.py"],
                expected_symbols=["pkg.router.dispatch_request"],
                required_citation_spans=[
                    CitationSpan(path="pkg/router.py", start_line=7, end_line=9)
                ],
            ),
            BenchmarkQuestion(
                id="mini-test-03",
                split="test",
                answerable=False,
                category="unanswerable",
                question="Where is the built-in GraphQL federation engine implemented?",
            ),
            BenchmarkQuestion(
                id="mini-test-04",
                split="test",
                answerable=False,
                category="unanswerable",
                question="How does the native Kafka consumer group rebalance partitions?",
            ),
        ],
    )
    return repo, dataset


def test_evaluate_answers_with_offline_mock_provider(tmp_path: Path) -> None:
    repo, dataset = _build_fixture_repo(tmp_path)

    report = evaluate_answers(dataset, repo, split="test", provider_mode="mock")

    assert report.provider_mode == "mock"
    assert report.provider_name == "mock"
    assert report.question_count == 4
    assert report.answerable_count == 2
    assert report.unanswerable_count == 2
    assert report.citation_precision == 1.0
    assert report.verified_claim_rate == 1.0
    assert report.unsupported_claim_rate == 0.0
    assert report.unverified_claim_rate == 0.0
    assert report.abstention_accuracy == 1.0
    assert report.false_abstention_rate == 0.0
    assert report.human_review_status == "not_reviewed"
    assert report.rubric_sample_size == 4
    assert all(q.tool_calls_used >= 1 for q in report.per_question)
    assert all(q.expected_file_hit is True for q in report.per_question if q.answerable)


def test_evaluate_answers_mixed_verification_and_abstention_metrics(tmp_path: Path) -> None:
    repo, dataset = _build_fixture_repo(tmp_path)

    # Script 4 single-turn responses:
    # q1: 1 verified claim (valid citation + valid identifier)
    # q2: 1 partial claim (valid citation, missing identifier) + 1 unverified claim (bad span)
    # q3 (unanswerable): abstains cleanly
    # q4 (unanswerable): hallucinates a fact instead of abstaining (invalid path)
    q1_ans = StructuredAnswer(
        answer_summary="register_route returns a route dict.",
        claims=[
            Claim(
                id="c1",
                text="register_route returns a dict with path and handler.",
                kind=ClaimKind.FACT,
                citations=[
                    ClaimCitation(
                        revision=_COMMIT_SHA,
                        path="pkg/router.py",
                        start_line=3,
                        end_line=5,
                    )
                ],
                identifiers=["register_route"],
            )
        ],
    )
    q2_ans = StructuredAnswer(
        answer_summary="dispatch_request handles incoming paths.",
        claims=[
            Claim(
                id="c1",
                text="dispatch_request calls nonexistent_helper.",
                kind=ClaimKind.FACT,
                citations=[
                    ClaimCitation(
                        revision=_COMMIT_SHA,
                        path="pkg/router.py",
                        start_line=7,
                        end_line=9,
                    )
                ],
                identifiers=["nonexistent_helper"],
            ),
            Claim(
                id="c2",
                text="Bad span citation.",
                kind=ClaimKind.FACT,
                citations=[
                    ClaimCitation(
                        revision=_COMMIT_SHA,
                        path="pkg/router.py",
                        start_line=1,
                        end_line=999,
                    )
                ],
                identifiers=[],
            ),
        ],
    )
    q3_ans = StructuredAnswer(
        answer_summary="No GraphQL engine found.",
        claims=[
            Claim(
                id="c1",
                text="Not found in repository.",
                kind=ClaimKind.NOT_FOUND,
            )
        ],
        searched=["search_symbol:GraphQL"],
    )
    q4_ans = StructuredAnswer(
        answer_summary="Hallucinated Kafka module.",
        claims=[
            Claim(
                id="c1",
                text="Kafka consumer is in pkg/kafka.py.",
                kind=ClaimKind.FACT,
                citations=[
                    ClaimCitation(
                        revision=_COMMIT_SHA,
                        path="pkg/kafka.py",
                        start_line=1,
                        end_line=5,
                    )
                ],
                identifiers=[],
            )
        ],
    )

    provider = MockLLMProvider(
        responses=[
            LLMResponse(content=q1_ans.model_dump_json(), model="scripted-v1"),
            LLMResponse(content=q2_ans.model_dump_json(), model="scripted-v1"),
            LLMResponse(content=q3_ans.model_dump_json(), model="scripted-v1"),
            LLMResponse(content=q4_ans.model_dump_json(), model="scripted-v1"),
        ],
        model_name="scripted-v1",
    )

    report = evaluate_answers(dataset, repo, split="test", provider=provider, rubric_sample_size=2)

    # Citations: 2 valid (q1.c1, q2.c1) out of 4 total (q2.c2 out-of-bounds, q4.c1 missing path)
    assert report.total_citations == 4
    assert report.valid_citations == 2
    assert report.citation_precision == 0.5

    # Claims: 1 verified, 1 partial, 2 unverified, 1 not_found -> 4 non-abstention claims
    assert report.non_abstention_claims == 4
    assert report.verified_claims == 1
    assert report.partial_claims == 1
    assert report.unverified_claims == 2
    assert report.not_found_claims == 1
    assert report.verified_claim_rate == 0.25
    assert report.unsupported_claim_rate == 0.75
    assert report.unverified_claim_rate == 0.5

    # Abstention: 1 of 2 unanswerable abstained
    assert report.abstention_accuracy == 0.5
    assert report.false_abstention_rate == 0.0
    assert report.rubric_sample_size == 2

    rubric = format_human_rubric_sheet(report)
    assert "NOT YET HUMAN-REVIEWED" in rubric
    assert "Sample size:** 2 of 4" in rubric


def test_write_outputs_and_cli_eval_answers(tmp_path: Path) -> None:
    repo, dataset = _build_fixture_repo(tmp_path)
    yaml_path = tmp_path / "mini_questions.yaml"
    import yaml

    yaml_path.write_text(
        yaml.safe_dump(dataset.model_dump(mode="json"), sort_keys=False),
        encoding="utf-8",
    )
    out_dir = tmp_path / "results"

    exit_code = cli_main(
        [
            "eval-answers",
            "--split",
            "test",
            "--provider",
            "mock",
            "--dataset",
            str(yaml_path),
            "--checkout-dir",
            str(repo),
            "--output-dir",
            str(out_dir),
            "--offline",
        ]
    )
    assert exit_code == 0

    answers_json = out_dir / "answers.json"
    answers_md = out_dir / "answers.md"
    rubric_md = out_dir / "human_rubric_answers.md"
    assert answers_json.is_file()
    assert answers_md.is_file()
    assert rubric_md.is_file()

    payload = json.loads(answers_json.read_text(encoding="utf-8"))
    assert payload["is_mock_baseline"] is True
    assert payload["human_review_status"] == "not_reviewed"
    assert payload["metrics"]["citation_precision"] == 1.0
    assert payload["metrics"]["abstention_accuracy"] == 1.0

    # Also verify direct helper round-trip
    report = evaluate_answers(dataset, repo, split="test", provider_mode="mock")
    j2, m2, r2 = write_answer_eval_outputs(report, tmp_path / "results2")
    assert j2.is_file() and m2.is_file() and r2.is_file()
