CREATE TABLE order_intent (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_hash TEXT NOT NULL,
    mode TEXT NOT NULL,
    account_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
    lots REAL NOT NULL,
    sl REAL,
    tp REAL,
    close_ticket TEXT,
    status TEXT NOT NULL,
    quote_json TEXT NOT NULL,
    fill_lots REAL NOT NULL DEFAULT 0,
    fill_price REAL,
    order_ticket TEXT,
    deal_ticket TEXT,
    position_ticket TEXT,
    request_id TEXT,
    retcode INTEGER,
    binding_error TEXT,
    reason TEXT,
    signal_id TEXT,
    created_at INTEGER NOT NULL,
    submitted_at INTEGER,
    filled_at INTEGER,
    updated_at INTEGER NOT NULL
);
CREATE INDEX order_intent_reconcile ON order_intent(account_key, status, created_at);
CREATE INDEX order_intent_signal ON order_intent(signal_id);

CREATE TABLE order_attempt (
    intent_id TEXT PRIMARY KEY REFERENCES order_intent(id),
    broker_comment TEXT NOT NULL UNIQUE,
    request_json TEXT NOT NULL,
    quote_json TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    result_json TEXT
);

CREATE TABLE broker_order (
    account_key TEXT NOT NULL,
    ticket TEXT NOT NULL,
    intent_id TEXT REFERENCES order_intent(id),
    payload_json TEXT NOT NULL,
    PRIMARY KEY (account_key, ticket)
);

CREATE TABLE broker_deal (
    account_key TEXT NOT NULL,
    ticket TEXT NOT NULL,
    intent_id TEXT REFERENCES order_intent(id),
    payload_json TEXT NOT NULL,
    PRIMARY KEY (account_key, ticket)
);

CREATE TABLE position_snapshot (
    account_key TEXT NOT NULL,
    ticket TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (account_key, ticket)
);

CREATE TABLE paper_position (
    ticket TEXT PRIMARY KEY,
    account_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    lots REAL NOT NULL,
    entry_price REAL NOT NULL,
    contract_size REAL NOT NULL,
    sl REAL,
    tp REAL,
    opened_at INTEGER NOT NULL
);
CREATE INDEX paper_position_owner ON paper_position(account_key, symbol);

CREATE TABLE paper_deal (
    ticket TEXT PRIMARY KEY,
    intent_id TEXT NOT NULL REFERENCES order_intent(id),
    account_key TEXT NOT NULL,
    position_ticket TEXT NOT NULL,
    volume REAL NOT NULL,
    price REAL NOT NULL,
    profit REAL NOT NULL,
    time INTEGER NOT NULL
);
CREATE INDEX paper_deal_owner ON paper_deal(account_key, time);

CREATE TABLE strategy_deployment (
    id TEXT PRIMARY KEY,
    revision_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    policy TEXT NOT NULL CHECK (policy IN ('display', 'alert', 'execute')),
    lots REAL NOT NULL,
    created_at INTEGER NOT NULL
);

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
    UNIQUE (deployment_id, account_key, bar_time, side)
);
CREATE INDEX signal_event_alert ON signal_event(disposition, created_at DESC);

CREATE TABLE audit_event (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    correlation_id TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
