import asyncio

import pytest

from chartfinance.market import Market
from chartfinance.market_brief_snapshot import SnapshotError, build_snapshot
from chartfinance.mt5.adapter import PERIODS


CUTOFF = 1_800_000_000
CHART_TIME = CUTOFF - PERIODS["H1"]


def candle(time, price, *, closed=True, revision=1, volume=10):
    return {"time": time, "open": price, "high": price + 1, "low": price - 1, "close": price,
            "is_closed": closed, "revision": revision, "tick_volume": volume}


def history(frame, *, direction=1, close_time=CUTOFF):
    period = PERIODS[frame]
    return [candle(close_time - period * (21 - index), 100 + index * direction) for index in range(21)]


class TestFeed:
    __test__ = False

    def __init__(self, pages, *, now=CUTOFF + 10):
        self.pages = pages
        self.now = now
        self.calls = []
        self.key = "mt5:demo:private-server"
        self.source = "mt5"
        self.connected = True
        self.generation = 1

    def clock(self):
        return self.now

    async def connection(self):
        return {"connection_key": self.key, "generation": self.generation, "source": self.source,
                "connected": self.connected, "account": "private-account"}

    async def bars(self, symbol, timeframe, *, end, limit):
        self.calls.append((symbol, timeframe, end, limit))
        rows = [row for row in self.pages.get(timeframe, []) if row["time"] < end]
        return {"bars": rows[-limit:], "connection_key": self.key, "symbol": symbol}


def brief(feed, **options):
    args = {"symbol": "EURUSD", "timeframe": "H1", "connection_key": feed.key, "bar_time": CHART_TIME,
            "bar_revision": 1, "report_language": "English", **options}
    return asyncio.run(build_snapshot(feed, **args))


def test_conflicting_timeframes_use_closed_bars_and_the_same_cutoff():
    primary = history("H1")
    primary[-1] = candle(CHART_TIME, 125, volume=0)
    primary.append(candle(CUTOFF, 300))
    higher = history("H4", direction=-1)
    # Even a historical bar already marked closed cannot enter the snapshot if it straddles the cutoff.
    higher.append(candle(CHART_TIME, 900))
    feed = TestFeed({"H1": primary, "H4": higher})

    snapshot = brief(feed)
    assert feed.calls == [("EURUSD", "H1", CUTOFF, 21), ("EURUSD", "H4", CUTOFF, 21)]
    assert snapshot["as_of_utc"] == "2027-01-15T08:00:00Z"
    assert snapshot["latest_close"] == 125
    state = snapshot["market_state"]
    assert state["chart"]["regime"] == "rising"
    assert state["higher_timeframe"]["regime"] == "falling"
    assert "opposite directions" in state["text"]
    assert state["higher_timeframe"]["recent_high"] < 100
    evidence = {item["id"]: item for item in snapshot["evidence"]}
    assert evidence["tick_volume"]["value"] == 0
    assert evidence["relative_tick_volume"]["value"] == 0
    assert evidence["tick_volume"]["status"] == "observed"
    watch = snapshot["what_to_watch"]
    assert watch["range_high"] == 120
    assert watch["range_low"] == 99
    assert watch["conditions"] == [
        {"operator": ">", "level": 120, "status_at_cutoff": "confirmed"},
        {"operator": "<", "level": 99, "status_at_cutoff": "unconfirmed"},
    ]
    assert "next completed H1 candle" in watch["text"]
    assert "private" not in str(snapshot)


def test_short_chart_history_preserves_nulls_and_cached_timing():
    feed = TestFeed({"H1": [candle(CHART_TIME, 2, volume=0)]}, now=CUTOFF + 8_000)
    feed.connected = False
    snapshot = brief(feed, report_language="Persian")
    assert len(snapshot["evidence"]) == 2
    assert snapshot["market_state"]["chart"]["regime"] is None
    assert snapshot["market_state"]["higher_timeframe"]["status"] == "unavailable"
    assert snapshot["market_state"]["cutoff_age_status"] == "older_than_interval"
    assert snapshot["market_state"]["feed_status"] == "cached"
    assert "داده‌های ذخیره‌شده" in snapshot["market_state"]["text"]
    assert snapshot["what_to_watch"]["status"] == "unavailable"
    assert snapshot["what_to_watch"]["range_high"] is None
    assert all(item["value"] is None and item["status"] == "unavailable" for item in snapshot["unavailable_metrics"])


def test_boundary_equality_is_unconfirmed_and_chart_gaps_are_named():
    primary = history("H1")
    primary[5]["time"] += 90
    feed = TestFeed({"H1": primary, "H4": history("H4", close_time=CUTOFF - PERIODS["H4"])})

    snapshot = brief(feed)
    assert snapshot["market_state"]["higher_timeframe"]["status"] == "older_than_interval"
    watch = snapshot["what_to_watch"]
    assert watch["range_high"] == snapshot["latest_close"]
    assert all(item["status_at_cutoff"] == "unconfirmed" for item in watch["conditions"])
    assert "timestamp gaps" in watch["text"]


@pytest.mark.parametrize("overrides", [{"bar_revision": 2}, {"connection_key": "fixture"}, {"bar_time": CHART_TIME - 1}])
def test_chart_identity_and_revision_must_match(overrides):
    feed = TestFeed({"H1": history("H1")})
    with pytest.raises(SnapshotError) as error:
        brief(feed, **overrides)
    assert error.value.status == 409
    assert error.value.code == "MARKET_BRIEF_CHART_CHANGED"


def test_real_fixture_reads_exact_chart_anchor_and_marks_synthetic(tmp_path):
    market = Market(tmp_path / "fixture.sqlite3", clock=lambda: CUTOFF + 15)

    async def read():
        page = await market.bars("EURUSD", "M15")
        anchor = page["bars"][-2]
        snapshot = await build_snapshot(market, symbol="EURUSD", timeframe="M15", connection_key=page["connection_key"],
                                        bar_time=anchor["time"], bar_revision=anchor["revision"], report_language="English")
        return snapshot, anchor

    snapshot, anchor = asyncio.run(read())
    assert snapshot["latest_close"] == anchor["close"]
    assert snapshot["latest_closed_bar_time"] == anchor["time"]
    assert snapshot["market_state"]["feed_status"] == "synthetic"
