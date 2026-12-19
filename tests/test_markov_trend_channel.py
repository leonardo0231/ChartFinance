import asyncio
from pathlib import Path

import pytest

from chartfinance.market import Market
from chartfinance.mt5.fixture import FixtureSource
from chartfinance.research import Research
from chartfinance.research.program import Program
from chartfinance.research.sdk import Bar
from chartfinance.storage import migrate


ID = "markov-trend-channel"
SOURCE = (Path(__file__).resolve().parents[1] / "examples" / f"{ID}.py").read_text(encoding="utf-8")
INSTRUMENTS = {row["symbol"]: {**row, "period": 300, "timeframe": "M5"}
               for row in FixtureSource().symbols()}


def program(symbol="XAUUSD", **parameters):
    return Program(SOURCE, "indicator", parameters, market=INSTRUMENTS[symbol])


def test_closed_aggregation_and_pivot_confirmation():
    sdk = program().on_bar.__globals__
    aggregate = sdk["ClosedCandles"](900)
    for stamp in (0, 300, 1200, 1500, 1800, 2100):
        assert aggregate.update(Bar(stamp, 10, 12, 9, 11)) is None
    assert aggregate.update(Bar(2400, 12, 14, 8, 13)) == (1800, 10, 14, 8, 13)

    swings = sdk["Swings"](2)
    highs = (12, 13, 18, 13, 12, 13, 19, 19, 12, 11)
    for index, high in enumerate(highs):
        pivots = swings.update(Bar(index * 3600, 10, high, 8 if index == 2 else 9, 11))
        if index == 4:
            assert [(pivot.side, pivot.time, pivot.price) for pivot in pivots] == [(1, 7200, 18), (-1, 7200, 8)]
        else:
            assert not pivots


def test_markov_rolling_pairs_dojis_gaps_and_paired_scoring():
    sdk = program().on_bar.__globals__
    model = sdk["Markov"](8, 2)
    candles = (1, 1, 0, -1, -1, 1, -1, 1, 1, -1)
    for index, body in enumerate(candles):
        row = model.update(sdk["Candle"](index * 900, 10, 12, 8, 10 + body))
        if index == 7:
            assert row["p_bullish"] is None
        if index == 8:
            assert tuple(row[key] for key in ("bull_bull", "bull_bear", "bear_bull", "bear_bear")) == (2, 1, 2, 1)
            assert row["dojis"] == 1 and row["p_bullish"] == pytest.approx(2 / 3)
            assert row["p_bearish"] == pytest.approx(1 / 3)
            assert row["baseline_bullish"] == pytest.approx(4 / 7)
            assert row["forecasts_scored"] == 0
    assert row["forecasts_scored"] == 1
    assert row["markov_brier"] == pytest.approx((2 / 3) ** 2)
    assert row["baseline_brier"] == pytest.approx((4 / 7) ** 2)
    row = model.update(sdk["Candle"](11 * 900, 10, 12, 8, 11))
    assert row["forecasts_scored"] == 1
    assert row["bear_bull"] == 2


@pytest.mark.parametrize(("name", "points", "adverse"), [
    ("double", [(-1, 10), (1, 20), (-1, 10.5)], 10),
    ("flag", [(-1, 10), (1, 30), (-1, 25), (1, 28), (-1, 23)], 23),
    ("triangle", [(-1, 10), (1, 20), (-1, 13), (1, 17)], 10),
    ("rectangle", [(-1, 10), (1, 20), (-1, 10), (1, 20)], 10),
    ("head_shoulders", [(-1, 13), (1, 20), (-1, 10), (1, 20), (-1, 13.5)], 10),
])
@pytest.mark.parametrize("side", [1, -1])
def test_pattern_geometry_is_directionally_symmetric(name, points, adverse, side):
    script = program(pattern=name)
    sdk = script.on_bar.__globals__
    mirror = lambda price: price if side > 0 else 100 - price
    legs = [sdk["Pivot"](kind * side, index * 600, mirror(price)) for index, (kind, price) in enumerate(points)]
    bars = [Bar(300, 15, 19, 12, 16), Bar(600, 15, 20, 12, 16), Bar(900, 15, 20.5, 12, 16)]
    if side < 0:
        bars = [Bar(b.time, mirror(b.open), mirror(b.low), mirror(b.high), mirror(b.close)) for b in bars]
    pattern = sdk["pattern_for"](legs, bars, side, 0.1, script.parameters)
    assert pattern.name == name
    assert pattern.extreme == mirror(adverse)
    if name == "double":
        assert pattern.trigger.at(1200) == mirror(20.5)


def test_channel_types_and_persistent_break_until_valid_new_anchors():
    script = program()
    sdk = script.on_bar.__globals__
    swings = sdk["Swings"](2)
    pivot, channel = sdk["Pivot"], sdk["Channel"]()
    upper, lower = swings.pivots[1], swings.pivots[-1]
    upper.extend([pivot(1, 0, 12), pivot(1, 900, 13)])
    lower.extend([pivot(-1, 0, 10), pivot(-1, 900, 11)])
    assert channel.update(swings, 1800, 13, 0.01, 0.01, script.parameters)[0] == "ascending"
    assert channel.update(swings, 1800, 11.7, 0.01, 0.01, script.parameters)[0] == "broken"
    assert channel.update(swings, 1800, 13, 0.01, 0.01, script.parameters)[0] == "broken"
    lower.append(pivot(-1, 1800, 13))
    assert channel.update(swings, 1800, 13, 0.01, 0.01, script.parameters)[0] == "converging"
    upper.append(pivot(1, 1800, 16))
    assert channel.update(swings, 1800, 13, 0.01, 0.01, script.parameters)[0] == "expanding"


def test_retest_order_and_stop_first_trade_lifecycle():
    script = program(entry="retest", commission=2.0, slippage_ticks=1)
    sdk = script.on_bar.__globals__
    study = sdk["Study"](script.market, script.parameters)
    study.bounds = (99, 120)
    pattern = sdk["Pattern"]("double", 0, 1200, sdk["horizontal"](1200, 105), 99, 100, 6)
    study.setup = sdk["Setup"](1, 900, 99, pattern=pattern)
    study.previous = Bar(1200, 103, 105, 102, 104)
    breakout = Bar(1500, 104, 108, 104, 107)
    events = []
    study.check_setup(breakout, [], 1, False, [], events)
    assert study.trades.order is None and study.setup.breakout == 1500
    study.previous = breakout
    touch = Bar(1800, 107, 107, 105, 106)
    study.check_setup(touch, [], 1, False, [], events)
    assert study.trades.order is None and study.setup.retest
    study.previous = touch
    study.check_setup(Bar(2100, 106, 109, 106, 108), [], 1, False, [], events)
    candidate = next(item for item in events if getattr(item, "event", "") == "candidate")
    assert candidate.fields["decision_time"] == 2400
    assert study.trades.position is None

    study.trades.update(Bar(2400, 108, 123, 98, 110, spread_points=20), events)
    records = {item.event: item.fields for item in events if hasattr(item, "event")}
    assert records["entry"]["price"] == pytest.approx(108.21)
    assert records["entry"]["initial_risk_usd"] <= 100
    assert records["ambiguous_bar"]["resolution"] == "stop_first"
    assert records["exit"]["reason"] == "Stop" and records["exit"]["result_r"] == pytest.approx(-1)


def test_limit_and_stop_limit_fill_ordering():
    sdk = program().on_bar.__globals__
    quotes = sdk["Quotes"]
    order = sdk["Order"]("1", 1, 1800, 98, 130, 110, 111, "stop_limit")
    assert order.check(quotes(Bar(900, 109, 115, 108, 114), 1, 2)) is None
    assert order.activated
    assert order.check(quotes(Bar(1200, 113, 114, 111, 112), 1, 2)) is None
    assert order.check(quotes(Bar(1500, 113, 114, 110, 112), 1, 2)) == (111, False, 111)
    stop = sdk["Order"]("2", -1, 1800, 120, 90, 110, 0, "stop")
    assert stop.check(quotes(Bar(1200, 109, 110, 108, 109), 1, 2)) == (107, True, 109)


def test_market_gap_rechecks_zone_and_broker_protective_distance():
    script = program()
    sdk = script.on_bar.__globals__
    trades = sdk["Trades"](script.market, script.parameters)
    trades.order = sdk["Order"]("1", 1, 1800, 99, 110, 0, 0, "market", bid_floor=99.5, bid_ceiling=100)
    events = []
    trades.update(Bar(900, 101, 102, 98, 99), events)
    assert events[-1].fields["reason"] == "execution_price_outside_entry_area"
    trades.order = sdk["Order"]("2", 1, 1800, 99.95, 110, 0, 0, "market")
    trades.update(Bar(1200, 100, 102, 99.5, 99.9), events)
    assert events[-1].fields["reason"] == "invalid_stop_at_execution"
    assert trades.position is None


def test_partial_exit_trailing_stop_and_gap_execution():
    script = program(management="partial_trail")
    sdk = script.on_bar.__globals__
    trades = sdk["Trades"](script.market, script.parameters)
    trades.order = sdk["Order"]("1", 1, 1800, 99, 106, 0, 0, "market")
    events = []
    trades.update(Bar(900, 100, 101, 99.5, 100.5, spread_points=10), events)
    assert trades.position.trim is not None
    trades.update(Bar(1200, 101, 102, 100.5, 102, spread_points=10), events)
    assert trades.position is not None and trades.position.trim is None
    swings = sdk["Swings"](2)
    new = sdk["Pivot"](-1, 600, 100.1)
    swings.pivots[-1].extend([sdk["Pivot"](-1, 300, 99.5), new])
    trades.trail([new], swings, Bar(1200, 101, 102, 100.5, 102), .01, events)
    assert trades.position.stop == pytest.approx(100.08)
    trades.update(Bar(1500, 100, 102, 99, 101), events)
    records = {item.event: item.fields for item in events if hasattr(item, "event")}
    assert records["trail"]["effective_time"] == 1500
    assert records["partial_exit"]["remaining_lots"] > 0
    assert records["exit"]["price"] == 100 and records["exit"]["reason"] == "Stop"


def test_default_fixture_runs_from_confirmed_pattern_to_simulated_exit():
    fixture = FixtureSource(clock=lambda: 1_700_000_040)
    script = program()
    for row in fixture.bars("XAUUSD", "M5", None, None, 20_000):
        assert script.bar(row, {}) == []
    lifecycle = {}
    for event in script.records:
        fields = event["fields"]
        if "setup_id" in fields:
            lifecycle.setdefault(fields["setup_id"], {})[event["event"]] = event
    completed = [events for events in lifecycle.values() if "exit" in events]
    assert completed
    for events in completed:
        pattern, candidate, entry = (events[k] for k in ("pattern", "candidate", "entry"))
        assert pattern["fields"]["confirmed_at"] >= pattern["fields"]["end"] + 3 * 300
        assert pattern["time"] <= candidate["time"] < entry["time"] <= events["exit"]["time"]
        assert entry["time"] == candidate["fields"]["decision_time"]
        assert entry["fields"]["initial_risk_usd"] <= 100


def test_seeded_preview_uses_broker_metadata_and_replay_records_are_causal(tmp_path):
    async def scenario():
        db = tmp_path / "markov.sqlite3"
        migrate(db)
        market = Market(db, clock=lambda: 1_700_000_040)
        research = Research(db, market)
        await market.start()
        try:
            await research.start()
            revision = research.get_script(ID)["latest_revision"]
            assert revision
            for symbol in ("EURUSD", "XAUUSD"):
                body = {"revision_id": revision, "symbol": symbol, "timeframe": "M5", "limit": 40,
                        "parameters": {"markov_window": 500, "markov_min_row": 1}}
                live = await research.preview(body)
                assert live["diagnostics"] == [] and live["signals"] == []
                assert live["research"]["market"]["contract_size"] == INSTRUMENTS[symbol]["contract_size"]
                records = live["research"]["records"]
                assert any(item["fields"].get("window_slots") == 500 for item in records)
                assert all(item["time"] <= live["research"]["last_closed_bar"] for item in records)
            snapshot = await research.create_snapshot({"symbol": "XAUUSD", "timeframe": "M5",
                                                       "limit": 300, "warmup": 400})
            body = {"revision_id": revision, "snapshot_id": snapshot["id"], "limit": 1000,
                    "parameters": {"markov_filter": False, "entry": "zone"}}
            full = await research.preview(body)
            cutoff = snapshot["from"] + 80 * 300
            prefix = await research.preview({**body, "cutoff": cutoff})
            assert prefix["research"]["records"] == [item for item in full["research"]["records"] if item["time"] <= cutoff]
            no_records = await research.preview({**body, "cutoff": cutoff, "include_records": False})
            assert "research" not in no_records and no_records["plots"] == prefix["plots"]
            invalid = await research.preview({"revision_id": revision, "symbol": "XAUUSD", "timeframe": "H1"})
            assert "requires an M5 chart" in invalid["diagnostics"][0]["message"]
        finally:
            await research.stop()
            await market.stop()

    asyncio.run(scenario())
