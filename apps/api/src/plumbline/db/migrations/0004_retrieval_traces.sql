-- 0004_retrieval_traces: persist retrieval candidate/score/reason traces (step 25).

CREATE TABLE IF NOT EXISTS retrieval_traces (
    id          INTEGER PRIMARY KEY,
    revision_id INTEGER NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    query       TEXT    NOT NULL,
    trace_json  TEXT    NOT NULL CHECK (json_valid(trace_json) AND json_type(trace_json) = 'object'),
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_retrieval_traces_revision
    ON retrieval_traces(revision_id, id DESC);
