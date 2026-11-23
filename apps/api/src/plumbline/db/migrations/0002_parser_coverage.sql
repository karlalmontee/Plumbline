-- 0002_parser_coverage: store per-revision parser coverage summary (prompt step 12).

ALTER TABLE revisions
ADD COLUMN parser_coverage_json TEXT
    CHECK (parser_coverage_json IS NULL
           OR (json_valid(parser_coverage_json)
               AND json_type(parser_coverage_json) = 'object'));
