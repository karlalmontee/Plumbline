-- 0005_tool_calls: persist per-step investigator tool calls for the trace UI (step 30).

CREATE TABLE IF NOT EXISTS tool_calls (
    id               INTEGER PRIMARY KEY,
    investigation_id TEXT    NOT NULL,
    revision_id      INTEGER NOT NULL REFERENCES revisions(id) ON DELETE CASCADE,
    step_index       INTEGER NOT NULL CHECK (step_index >= 1),
    tool_name        TEXT    NOT NULL,
    arguments_json   TEXT    NOT NULL CHECK (json_valid(arguments_json)),
    summary          TEXT    NOT NULL,
    latency_ms       REAL    NOT NULL CHECK (latency_ms >= 0.0),
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_tool_calls_investigation
    ON tool_calls(investigation_id, step_index);
