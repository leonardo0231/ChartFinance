"""Timeframes used by bundled Pine scripts outside the main chart's intervals."""

from datetime import timedelta

from .mt5.adapter import MarketError, utc


NATIVE = {
    **{str(n): f"M{n}" for n in (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30)},
    **{str(n * 60): f"H{n}" for n in (1, 2, 3, 4, 6, 8, 12)},
    "D": "D1", "W": "W1", "M": "MN1",
}


def timeframe_spec(value, fixture=False):
    unit = {"1D": "D", "1W": "W", "1M": "M"}.get(value, value)
    if unit in NATIVE:
        native = NATIVE[unit]
        seconds = int(unit) * 60 if unit.isdecimal() else {"D": 86400, "W": 604800, "M": None}[unit]
        return unit, native, seconds
    if fixture and unit.isascii() and unit.isdecimal() and 1 <= int(unit) <= 1440:
        return unit, unit, int(unit) * 60
    raise MarketError("pine_timeframe", f"The market feed does not provide Pine timeframe {value}.")


def interval_end(stamp, seconds):
    if seconds is not None:
        return stamp + seconds
    following = utc(stamp).replace(day=28) + timedelta(days=4)
    return int(following.replace(day=1).timestamp())


def fixture_rows(fixture, symbol, unit, native, seconds, end, limit, now):
    if unit not in ("W", "M"):
        return fixture.bars(symbol, native, None, end, limit, now, period=seconds)
    # Match calendar buckets across history requests and exclude a partial leading bucket.
    days = 7 if unit == "W" else 31
    grouped = {}
    for bar in fixture.bars(symbol, "D1", None, end, (limit + 1) * days, now):
        date = utc(bar["time"])
        start = int((date - timedelta(days=date.weekday()) if unit == "W" else date.replace(day=1)).timestamp())
        if start in grouped:
            row = grouped[start]
            row["high"] = max(row["high"], bar["high"])
            row["low"] = min(row["low"], bar["low"])
            row["close"] = bar["close"]
            row["tick_volume"] += bar["tick_volume"]
        elif bar["time"] == start:
            grouped[start] = {**bar, "time": start}
    return list(grouped.values())[-limit:]
