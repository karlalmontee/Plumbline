-- 0001_initial: core schema (spec section 12).
-- Conventions:
--   * Line numbers are ONE-BASED and inclusive (start_line <= end_line) everywhere.
--   * Paths are POSIX, relative to the snapshot root, never absolute, never containing "..".
--   * Timestamps are ISO-8601 UTC text.
--   * Child rows are deleted with their parent (ON DELETE CASCADE).

CREATE TABLE repositories (
    id             INTEGER PRIMARY KEY,
    provider       TEXT NOT NULL CHECK (provider IN ('github')),
    canonical_url  TEXT NOT NULL UNIQUE CHECK (canonical_url LIKE 'https://%'),
    display_name   TEXT NOT NULL CHECK (length(display_name) > 0),
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE revisions (
    id              INTEGER PRIMARY KEY,
    repository_id   INTEGER NOT NULL REFERENCES repositories (id) ON DELETE CASCADE,
    commit_sha      TEXT NOT NULL
                    CHECK (length(commit_sha) = 40 AND commit_sha NOT GLOB '*[^0-9a-f]*'),
    branch_label    TEXT,
    indexed_at      TEXT,
    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'indexing', 'ready', 'failed')),
    parser_version  TEXT NOT NULL,
    config_hash     TEXT NOT NULL CHECK (length(config_hash) > 0),
    UNIQUE (repository_id, commit_sha, config_hash)
);

CREATE TABLE files (
    id             INTEGER PRIMARY KEY,
    revision_id    INTEGER NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    path           TEXT NOT NULL
                   CHECK (length(path) > 0
                          AND substr(path, 1, 1) <> '/'
                          AND instr(path, '\') = 0
                          AND path <> '..' AND path NOT LIKE '../%'
                          AND path NOT LIKE '%/../%' AND path NOT LIKE '%/..'),
    language       TEXT,
    size_bytes     INTEGER NOT NULL CHECK (size_bytes >= 0),
    content_hash   TEXT,
    parse_status   TEXT CHECK (parse_status IN ('ok', 'partial', 'failed')),
    skip_reason    TEXT,
    UNIQUE (revision_id, path)
);

CREATE TABLE symbols (
    id              INTEGER PRIMARY KEY,
    file_id         INTEGER NOT NULL REFERENCES files (id) ON DELETE CASCADE,
    name            TEXT NOT NULL CHECK (length(name) > 0),
    qualified_name  TEXT NOT NULL CHECK (length(qualified_name) > 0),
    kind            TEXT NOT NULL CHECK (kind IN ('module', 'class', 'function', 'method')),
    start_line      INTEGER NOT NULL CHECK (start_line >= 1),
    end_line        INTEGER NOT NULL,
    signature       TEXT,
    docstring       TEXT,
    CHECK (end_line >= start_line)
);
CREATE INDEX symbols_file ON symbols (file_id);
CREATE INDEX symbols_qualified_name ON symbols (qualified_name);

CREATE TABLE edges (
    id                 INTEGER PRIMARY KEY,
    revision_id        INTEGER NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    source_id          INTEGER NOT NULL REFERENCES symbols (id) ON DELETE CASCADE,
    target_id          INTEGER NOT NULL REFERENCES symbols (id) ON DELETE CASCADE,
    edge_type          TEXT NOT NULL CHECK (edge_type IN ('IMPORTS', 'DEFINES', 'CALLS', 'EXTENDS',
                                                          'ROUTES_TO', 'REFERENCES',
                                                          'CO_CHANGES_WITH')),
    origin             TEXT NOT NULL CHECK (origin IN ('parser', 'resolver', 'heuristic', 'history')),
    resolution_method  TEXT CHECK (resolution_method IN ('local_scope', 'import_map', 'module_attr',
                                                         'reexport', 'self_method', 'inheritance',
                                                         'textual')),
    confidence         REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
    evidence_file_id   INTEGER REFERENCES files (id) ON DELETE CASCADE,
    evidence_start     INTEGER,
    evidence_end       INTEGER,
    -- Spec 4: a CALLS edge only exists when the resolver bound it; textual matches are REFERENCES.
    CHECK (edge_type <> 'CALLS'
           OR (origin = 'resolver'
               AND resolution_method IS NOT NULL
               AND resolution_method <> 'textual')),
    -- Spec 8: historical co-change is its own origin and never masquerades as structure.
    CHECK ((edge_type = 'CO_CHANGES_WITH') = (origin = 'history')),
    -- Evidence span is all-or-nothing and well-formed.
    CHECK ((evidence_file_id IS NULL AND evidence_start IS NULL AND evidence_end IS NULL)
           OR (evidence_file_id IS NOT NULL AND evidence_start >= 1
               AND evidence_end >= evidence_start))
);
CREATE INDEX edges_revision_type ON edges (revision_id, edge_type);
CREATE INDEX edges_source ON edges (source_id);
CREATE INDEX edges_target ON edges (target_id);

-- Edge endpoints and evidence must belong to the edge's own revision. Missing rows are left to the
-- foreign-key check so the error says what actually went wrong.
CREATE TRIGGER edges_same_revision_insert BEFORE INSERT ON edges
WHEN EXISTS (SELECT 1 FROM symbols s JOIN files f ON f.id = s.file_id
             WHERE s.id IN (NEW.source_id, NEW.target_id) AND f.revision_id <> NEW.revision_id)
  OR EXISTS (SELECT 1 FROM files f
             WHERE f.id = NEW.evidence_file_id AND f.revision_id <> NEW.revision_id)
BEGIN
    SELECT RAISE(ABORT, 'edge endpoints and evidence must belong to the edge revision');
END;

CREATE TRIGGER edges_same_revision_update BEFORE UPDATE ON edges
WHEN EXISTS (SELECT 1 FROM symbols s JOIN files f ON f.id = s.file_id
             WHERE s.id IN (NEW.source_id, NEW.target_id) AND f.revision_id <> NEW.revision_id)
  OR EXISTS (SELECT 1 FROM files f
             WHERE f.id = NEW.evidence_file_id AND f.revision_id <> NEW.revision_id)
BEGIN
    SELECT RAISE(ABORT, 'edge endpoints and evidence must belong to the edge revision');
END;

CREATE TABLE chunks (
    id          INTEGER PRIMARY KEY,
    file_id     INTEGER NOT NULL REFERENCES files (id) ON DELETE CASCADE,
    symbol_id   INTEGER REFERENCES symbols (id) ON DELETE CASCADE,
    text        TEXT NOT NULL,
    header      TEXT NOT NULL,
    start_line  INTEGER NOT NULL CHECK (start_line >= 1),
    end_line    INTEGER NOT NULL,
    chunk_hash  TEXT NOT NULL CHECK (length(chunk_hash) > 0),
    CHECK (end_line >= start_line)
);
CREATE INDEX chunks_file ON chunks (file_id);
CREATE INDEX chunks_hash ON chunks (chunk_hash);

CREATE TABLE jobs (
    id             INTEGER PRIMARY KEY,
    revision_id    INTEGER NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    stage          TEXT NOT NULL,
    progress       REAL NOT NULL DEFAULT 0.0 CHECK (progress >= 0.0 AND progress <= 1.0),
    status         TEXT NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    warnings_json  TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(warnings_json)
                                                     AND json_type(warnings_json) = 'array'),
    error          TEXT,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX jobs_revision ON jobs (revision_id);
