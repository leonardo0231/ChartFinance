ALTER TABLE signal_event RENAME TO signal_event_previous;

CREATE TABLE signal_event (
    id TEXT PRIMARY KEY,
    deployment_id TEXT NOT NULL REFERENCES strategy_deployment(id),
    revision_id TEXT NOT NULL,
    account_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    bar_time INTEGER NOT NULL,
    side TEXT NOT NULL,
    reason TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    disposition TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    mirror_account TEXT,
    source TEXT NOT NULL DEFAULT 'strategy',
    UNIQUE (deployment_id, account_key, bar_time, side, source)
);

INSERT INTO signal_event (id,deployment_id,revision_id,account_key,symbol,timeframe,bar_time,side,reason,payload_json,disposition,created_at,mirror_account)
SELECT id,deployment_id,revision_id,account_key,symbol,timeframe,bar_time,side,reason,payload_json,disposition,created_at,mirror_account
FROM signal_event_previous;

DROP TABLE signal_event_previous;
CREATE INDEX signal_event_alert ON signal_event(disposition, created_at DESC);
CREATE INDEX signal_event_mirror ON signal_event(mirror_account, created_at DESC);
CREATE INDEX signal_event_account ON signal_event(account_key, created_at DESC);
