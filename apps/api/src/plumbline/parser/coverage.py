"""Parser coverage calculation and crash-safe snapshot parsing (prompt step 12)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from plumbline.db.models import ParserCoverage, ParseStatus, StatusCoverage
from plumbline.parser.base import LanguageParser, ParseResult, ParserRegistry
from plumbline.parser.python_parser import module_name_from_path

if TYPE_CHECKING:
    from plumbline.ingest.scanner import ScannedFile


def parse_file_safe(parser: LanguageParser, path: str, source: bytes) -> ParseResult:
    """Parse ``source`` with ``parser``, converting any unexpected error into a FAILED result."""
    line_count = len(source.splitlines())
    try:
        return parser.parse(path, source)
    except Exception as exc:
        return ParseResult(
            path=path,
            language=parser.language,
            module_name=module_name_from_path(path),
            symbols=(),
            imports=(),
            dunder_all=None,
            has_errors=True,
            parse_status=ParseStatus.FAILED,
            line_count=line_count,
            error_count=1,
            error_message=f"{type(exc).__name__}: {exc}",
        )


def compute_coverage(
    results: Sequence[ParseResult],
    *,
    unsupported_files: Sequence[tuple[str | None, int]] = (),
) -> ParserCoverage:
    """Aggregate file and line counts by parse status and language."""
    ok_files = ok_lines = 0
    partial_files = partial_lines = 0
    failed_files = failed_lines = 0
    unsupported_count = unsupported_lines = 0
    by_language: dict[str, dict[str, int]] = {}

    for res in results:
        lang_counts = by_language.setdefault(
            res.language,
            {"ok": 0, "partial": 0, "failed": 0, "unsupported": 0},
        )
        if res.parse_status is ParseStatus.OK:
            ok_files += 1
            ok_lines += res.line_count
            lang_counts["ok"] += 1
        elif res.parse_status is ParseStatus.PARTIAL:
            partial_files += 1
            partial_lines += res.line_count
            lang_counts["partial"] += 1
        else:
            failed_files += 1
            failed_lines += res.line_count
            lang_counts["failed"] += 1

    for lang, lines in unsupported_files:
        unsupported_count += 1
        unsupported_lines += max(0, lines)
        lang_key = lang or "unknown"
        lang_counts = by_language.setdefault(
            lang_key,
            {"ok": 0, "partial": 0, "failed": 0, "unsupported": 0},
        )
        lang_counts["unsupported"] += 1

    unsupported_frameworks = sorted({fw for res in results for fw in res.unsupported_frameworks})

    unsupported_frameworks = sorted(
        {fw for res in results for fw in res.unsupported_frameworks}
    )

    return ParserCoverage(
        ok=StatusCoverage(files=ok_files, lines=ok_lines),
        partial=StatusCoverage(files=partial_files, lines=partial_lines),
        failed=StatusCoverage(files=failed_files, lines=failed_lines),
        unsupported=StatusCoverage(files=unsupported_count, lines=unsupported_lines),
        total_files=ok_files + partial_files + failed_files + unsupported_count,
        total_lines=ok_lines + partial_lines + failed_lines + unsupported_lines,
        by_language=dict(sorted(by_language.items())),
        unsupported_frameworks=unsupported_frameworks,
    )


def parse_snapshot(
    snapshot_root: Path,
    allowed_files: Sequence[ScannedFile],
    registry: ParserRegistry,
) -> tuple[list[ParseResult], ParserCoverage]:
    """Parse every supported allowed file in ``snapshot_root`` and compute coverage."""
    results: list[ParseResult] = []
    unsupported: list[tuple[str | None, int]] = []

    for af in allowed_files:
        file_path = snapshot_root / af.path
        try:
            source = file_path.read_bytes()
        except OSError as exc:
            if af.language and registry.get(af.language) is not None:
                results.append(
                    ParseResult(
                        path=af.path,
                        language=af.language,
                        module_name=module_name_from_path(af.path),
                        symbols=(),
                        imports=(),
                        dunder_all=None,
                        has_errors=True,
                        parse_status=ParseStatus.FAILED,
                        line_count=0,
                        error_count=1,
                        error_message=f"{type(exc).__name__}: {exc}",
                    )
                )
            else:
                unsupported.append((af.language, 0))
            continue

        parser = registry.get(af.language) if af.language else None
        if parser is None:
            unsupported.append((af.language, len(source.splitlines())))
            continue
        results.append(parse_file_safe(parser, af.path, source))

    return results, compute_coverage(results, unsupported_files=unsupported)


__all__ = [
    "ParserCoverage",
    "StatusCoverage",
    "compute_coverage",
    "parse_file_safe",
    "parse_snapshot",
]
