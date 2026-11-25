-- 0006_answer_cache: cache verified ask responses by SHA, normalised question, model, config (step 32).

CREATE TABLE IF NOT EXISTS answer_cache (
    id            INTEGER PRIMARY KEY,
    commit_sha    TEXT    NOT NULL CHECK (length(commit_sha) = 40),
    question_norm TEXT    NOT NULL,
    model_name    TEXT    NOT NULL,
    config_hash   TEXT    NOT NULL,
    response_json TEXT    NOT NULL CHECK (json_valid(response_json) AND json_type(response_json) = 'object'),
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (commit_sha, question_norm, model_name, config_hash)
);

CREATE INDEX IF NOT EXISTS idx_answer_cache_lookup
    ON answer_cache(commit_sha, question_norm, model_name, config_hash);
