CREATE TABLE parameter_sweep (
    id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL REFERENCES dataset_snapshot(id),
    revision_id TEXT NOT NULL REFERENCES script_revision(id),
    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','canceled')),
    axes TEXT NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    error TEXT
);

CREATE TABLE sweep_cell (
    sweep_id TEXT NOT NULL REFERENCES parameter_sweep(id),
    x INTEGER NOT NULL,
    y INTEGER NOT NULL,
    run_id TEXT NOT NULL UNIQUE REFERENCES backtest_run(id),
    return_pct REAL,
    PRIMARY KEY (sweep_id, x, y)
) WITHOUT ROWID;
