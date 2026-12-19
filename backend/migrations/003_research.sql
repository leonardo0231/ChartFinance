CREATE TABLE script (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('indicator','strategy')),
    source TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE script_revision (
    id TEXT PRIMARY KEY,
    script_id TEXT NOT NULL REFERENCES script(id),
    number INTEGER NOT NULL,
    source TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    manifest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(script_id, number)
);

CREATE TABLE dataset_snapshot (
    id TEXT PRIMARY KEY,
    manifest TEXT NOT NULL,
    payload BLOB NOT NULL
);

CREATE TABLE backtest_run (
    id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES dataset_snapshot(id),
    revision_id TEXT NOT NULL REFERENCES script_revision(id),
    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','canceled')),
    progress REAL NOT NULL DEFAULT 0,
    settings TEXT NOT NULL,
    result BLOB,
    error TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    duration_ms INTEGER,
    output_bytes INTEGER
);

CREATE INDEX backtest_run_created_at ON backtest_run(created_at DESC);
