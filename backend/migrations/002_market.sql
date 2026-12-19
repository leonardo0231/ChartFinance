CREATE TABLE IF NOT EXISTS market_state (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_instrument (
    connection_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    metadata TEXT NOT NULL,
    PRIMARY KEY (connection_key, symbol)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS market_bar (
    connection_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    time INTEGER NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    tick_volume INTEGER NOT NULL,
    real_volume INTEGER NOT NULL,
    spread_points INTEGER NOT NULL,
    is_closed INTEGER NOT NULL CHECK (is_closed IN (0, 1)),
    revision INTEGER NOT NULL DEFAULT 1,
    received_at_utc INTEGER NOT NULL,
    PRIMARY KEY (connection_key, symbol, timeframe, time)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS market_tick (
    connection_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    time_msc INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    bid REAL NOT NULL,
    ask REAL NOT NULL,
    last REAL NOT NULL,
    volume INTEGER NOT NULL,
    volume_real REAL NOT NULL,
    flags INTEGER NOT NULL,
    PRIMARY KEY (connection_key, symbol, time_msc, sequence)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS market_tick_coverage (
    connection_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    start_msc INTEGER NOT NULL,
    end_msc INTEGER NOT NULL,
    complete INTEGER NOT NULL CHECK (complete IN (0, 1)),
    reason TEXT,
    received_at_utc INTEGER NOT NULL,
    PRIMARY KEY (connection_key, symbol, start_msc, end_msc)
) WITHOUT ROWID;
