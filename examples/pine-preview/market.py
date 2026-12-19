"""Read candle snapshots for the isolated Pine preview."""

from argparse import ArgumentParser
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import sys
from time import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from chartfinance.mt5.adapter import MarketError, _bar_rows, utc
from chartfinance.mt5.fixture import FixtureSource, PERIODS


MINUTES = {**{n: f"M{n}" for n in (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30)},
           **{n * 60: f"H{n}" for n in (1, 2, 3, 4, 6, 8, 12)}}
FRAMES = {str(n): (frame, n * 60) for n, frame in MINUTES.items()}
FRAMES.update({"D": ("D1", 86400), "W": ("W1", 604800), "M": ("MN1", None)})


def bucket(stamp, unit):
    day = utc(stamp)
    if unit == "W":
        return stamp - day.weekday() * 86400
    return int(day.replace(day=1).timestamp())


def end_of_month(stamp):
    following = utc(stamp).replace(day=28) + timedelta(days=4)
    return int(following.replace(day=1).timestamp())


def fixture_bars(symbol, frame, unit, seconds, end, limit, now):
    source = FixtureSource()
    if unit in ("W", "M"):
        grouped = {}
        for bar in source.bars(symbol, "D1", None, end, (limit + 1) * (31 if unit == "M" else 7), now):
            start = bucket(bar["time"], unit)
            if start not in grouped:
                grouped[start] = {**bar, "time": start}
                continue
            period = grouped[start]
            period["high"] = max(period["high"], bar["high"])
            period["low"] = min(period["low"], bar["low"])
            period["close"] = bar["close"]
            period["tick_volume"] += bar["tick_volume"]
        return list(grouped.values())
    # The fixture accepts additional native MT5 intervals in this preview process.
    PERIODS.setdefault(frame, seconds)
    return source.bars(symbol, frame, None, end, limit + 1, now)


def mt5_bars(symbol, frame, end, limit):
    import MetaTrader5 as mt5

    terminal = os.environ.get("CF_MT5_EXE")
    if not mt5.initialize(*((terminal,) if terminal else ()), timeout=3000):
        raise ValueError("Open MetaTrader 5 and connect to your broker, then refresh.")
    try:
        if not mt5.symbol_info(symbol):
            raise ValueError(f"MT5 does not recognize {symbol}. Enter the exact broker symbol.")
        rows = mt5.copy_rates_from(symbol, getattr(mt5, f"TIMEFRAME_{frame}"), utc(end - 1), limit + 1)
        return _bar_rows(mt5, rows)
    finally:
        mt5.shutdown()


def load(source, symbol, timeframe, start, end, limit):
    unit = {"1D": "D", "1W": "W", "1M": "M"}.get(timeframe, timeframe)
    if unit not in FRAMES:
        raise ValueError(f"The market feed does not provide timeframe {timeframe}.")
    if not re.fullmatch(r"[a-zA-Z0-9_.#\-]{1,64}", symbol):
        raise ValueError("Enter a valid market symbol.")
    frame, seconds = FRAMES[unit]
    now = int(time())
    cutoff = min(now + 1, end if end is not None else now + 1)
    rows = (fixture_bars(symbol, frame, unit, seconds, cutoff, limit, now)
            if source == "fixture" else mt5_bars(symbol, frame, cutoff, limit))
    bars = []
    for row in rows:
        stamp = row["time"]
        close_time = stamp + seconds if seconds else end_of_month(stamp)
        if (start is not None and stamp * 1000 < start) or close_time > now:
            continue
        bars.append({"time": stamp * 1000, "open": row["open"], "high": row["high"],
                     "low": row["low"], "close": row["close"],
                     "volume": row["real_volume"] or row["tick_volume"]})
    return bars[-limit:]


def main():
    parser = ArgumentParser()
    parser.add_argument("source", choices=("fixture", "mt5"))
    parser.add_argument("symbol")
    parser.add_argument("timeframe")
    parser.add_argument("limit", type=int, choices=range(1, 3001), metavar="LIMIT")
    parser.add_argument("--from-ms", type=int)
    parser.add_argument("--to-ms", type=int)
    args = parser.parse_args()
    try:
        end = args.to_ms // 1000 + 1 if args.to_ms is not None else None
        result = {"bars": load(args.source, args.symbol, args.timeframe, args.from_ms, end, args.limit)}
    except (ImportError, MarketError, ValueError, RuntimeError, OverflowError, OSError) as exc:
        result = {"error": getattr(exc, "message", str(exc))}
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
