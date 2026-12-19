import json
import sqlite3
from collections import defaultdict
from contextlib import closing, contextmanager
from time import time


BAR_VALUES = ("open", "high", "low", "close", "tick_volume", "real_volume", "spread_points", "is_closed")
TICK_VALUES = ("bid", "ask", "last", "volume", "volume_real", "flags")


class MarketCache:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def _open(self):
        with closing(sqlite3.connect(self.path, timeout=4)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def remember_source(self, key):
        with self._open() as db:
            db.execute("INSERT INTO market_state VALUES ('mt5_connection', ?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (key,))

    def remembered_source(self):
        with self._open() as db:
            row = db.execute("SELECT value FROM market_state WHERE name='mt5_connection'").fetchone()
            return row["value"] if row else None

    def symbols(self, key):
        with self._open() as db:
            return [json.loads(row["metadata"]) for row in db.execute(
                "SELECT metadata FROM market_instrument WHERE connection_key=? ORDER BY symbol", (key,)
            )]

    def save_symbols(self, key, rows):
        if not rows:
            return
        with self._open() as db:
            db.execute("DELETE FROM market_instrument WHERE connection_key=?", (key,))
            db.executemany("INSERT INTO market_instrument VALUES (?,?,?)", (
                (key, row["symbol"], json.dumps(row, separators=(",", ":"))) for row in rows
            ))

    def bars(self, key, symbol, timeframe, start, end, limit):
        with self._open() as db:
            rows = db.execute(
                "SELECT time,open,high,low,close,tick_volume,real_volume,spread_points,is_closed,revision "
                "FROM market_bar WHERE connection_key=? AND symbol=? AND timeframe=? AND time>=? AND time<? "
                "ORDER BY time DESC LIMIT ?", (key, symbol, timeframe, start or 0, end or 2**63 - 1, limit)
            ).fetchall()
        return [{**dict(row), "is_closed": bool(row["is_closed"])} for row in reversed(rows)]

    def save_bars(self, key, symbol, timeframe, rows):
        if not rows:
            return []
        now = int(time())
        updates = []
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            old = {row["time"]: row for row in db.execute(
                "SELECT * FROM market_bar WHERE connection_key=? AND symbol=? AND timeframe=? AND time BETWEEN ? AND ?",
                (key, symbol, timeframe, rows[0]["time"], rows[-1]["time"])
            )}
            for index, row in enumerate(rows):
                previous = old.get(row["time"])
                if previous and previous["is_closed"] and not row["is_closed"]:
                    row = {**row, **{name: previous[name] for name in BAR_VALUES}, "is_closed": True}
                    rows[index] = row
                values = tuple(row[field] for field in BAR_VALUES)
                changed = not previous or values != tuple(previous[field] for field in BAR_VALUES)
                revision = (previous["revision"] + int(changed)) if previous else 1
                if changed:
                    updates.append((key, symbol, timeframe, row["time"], *values, revision, now))
                row["revision"] = revision
            db.executemany(
                "INSERT INTO market_bar VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(connection_key,symbol,timeframe,time) DO UPDATE SET open=excluded.open, high=excluded.high, "
                "low=excluded.low, close=excluded.close, tick_volume=excluded.tick_volume, real_volume=excluded.real_volume, "
                "spread_points=excluded.spread_points, is_closed=excluded.is_closed, revision=excluded.revision, "
                "received_at_utc=excluded.received_at_utc", updates
            )
        return rows

    def ticks(self, key, symbol, start, end, limit):
        with self._open() as db:
            rows = db.execute(
                "SELECT time_msc, sequence, bid, ask, last, volume, volume_real, flags FROM market_tick "
                "WHERE connection_key=? AND symbol=? AND time_msc>=? AND time_msc<? ORDER BY time_msc, sequence LIMIT ?",
                (key, symbol, start, end, limit)
            ).fetchall()
            intervals = db.execute(
                "SELECT start_msc,end_msc,complete,reason FROM market_tick_coverage "
                "WHERE connection_key=? AND symbol=? AND end_msc>? AND start_msc<? ORDER BY start_msc,end_msc",
                (key, symbol, start, end)
            ).fetchall()
        watermark = start
        reason = None
        for interval in intervals:
            if interval["reason"] == "overlap_conflict":
                reason = "The terminal returned inconsistent tick order or multiplicity in an overlapping interval."
                break
            if interval["complete"] and interval["start_msc"] <= watermark:
                watermark = max(watermark, interval["end_msc"])
        complete = watermark >= end and not reason and len(rows) < limit
        return [{**dict(row), "source": "mt5"} for row in rows], complete, reason

    def save_ticks(self, key, symbol, start, end, ticks, complete, reason, overlap_start=None):
        by_time = defaultdict(list)
        for row in ticks:
            by_time[row["time_msc"]].append(tuple(row[field] for field in TICK_VALUES))
        with self._open() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = defaultdict(list)
            for row in db.execute(
                "SELECT * FROM market_tick WHERE connection_key=? AND symbol=? AND time_msc>=? AND time_msc<? ORDER BY time_msc,sequence",
                (key, symbol, overlap_start if overlap_start is not None else start, end)
            ):
                previous[row["time_msc"]].append(tuple(row[field] for field in TICK_VALUES))
            conflict = any(by_time.get(stamp, []) != values for stamp, values in previous.items())
            if conflict:
                complete, reason = False, "overlap_conflict"
            db.executemany("INSERT INTO market_tick VALUES (?,?,?,?,?,?,?,?,?,?)", (
                (key, symbol, stamp, sequence, *values)
                for stamp, rows in by_time.items() if stamp >= start and stamp not in previous for sequence, values in enumerate(rows)
            ))
            db.execute(
                "INSERT INTO market_tick_coverage VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(connection_key,symbol,start_msc,end_msc) DO UPDATE SET complete=excluded.complete, "
                "reason=excluded.reason,received_at_utc=excluded.received_at_utc "
                "WHERE COALESCE(market_tick_coverage.reason,'') <> 'overlap_conflict' AND "
                "(market_tick_coverage.complete=0 OR excluded.reason='overlap_conflict')",
                (key, symbol, start, end, int(complete), reason, int(time()))
            )
