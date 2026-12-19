from pathlib import Path

import pytest

from chartfinance.research.program import Program


SOURCE = Path(__file__).resolve().parents[1] / "backtests" / "confluence-v2" / "strategy.py"


def continuation_program(combined):
    program = Program(SOURCE.read_text(encoding="utf-8"), "strategy",
                      {"combined": combined, "expiryBars": 1})
    program.bar({"time": 900, "open": 110, "high": 111.5, "low": 109.5,
                 "close": 111, "tick_volume": 100}, {})
    # Seed the already confirmed swings, zones and averages before the breakout candle.
    program.state.update(
        atr=2.5,
        trend=1,
        swings={1: (111.5, 104, False)},
        lux_levels={1: 112},
        volume_fast=100,
        volume_slow=100,
        smart_fast=110,
        smart_slow=108,
        smart_trend=106,
        smart_zones=[(1, 108, 112, 110), (-1, 123, 128, 125.5)],
    )
    return program


def breakout(program, volume):
    return program.bar({"time": 1800, "open": 111, "high": 126, "low": 109,
                        "close": 113, "tick_volume": volume}, {})


def test_combined_arms_at_retracement_caps_target_and_withdraws_on_expiry():
    program = continuation_program(combined=True)

    signal, = breakout(program, volume=1000)
    assert signal["side"] == "buy"
    assert "Price Action BOS" in signal["reason"]
    assert "LuxAlgo 112.00" in signal["reason"]
    assert "Smart Zone" in signal["reason"]
    assert signal["limit"] == pytest.approx(110.49)
    assert signal["sl"] == pytest.approx(103.292857)
    assert signal["tp1"] == pytest.approx(117.687143)
    assert signal["tp"] == pytest.approx(122.823214)
    assert signal["breakeven"] is True

    withdrawal, = program.bar({"time": 2700, "open": 113, "high": 115, "low": 112,
                               "close": 114, "tick_volume": 100}, {})
    assert withdrawal["side"] == "cancel"
    assert "expired" in withdrawal["reason"]
    assert "limit" not in withdrawal


def test_baseline_retains_the_break_without_lux_volume_confirmation():
    assert breakout(continuation_program(combined=True), volume=100) == []

    signal, = breakout(continuation_program(combined=False), volume=100)
    assert signal["side"] == "buy"
    assert signal["limit"] == pytest.approx(110.49)
    assert signal["sl"] == pytest.approx(103.292857)
    assert signal["tp"] == pytest.approx(signal["limit"] + 3 * (signal["limit"] - signal["sl"]))


@pytest.mark.parametrize("side", [1, -1])
def test_swing_retest_clamps_inward_and_consumes_first_touch(side):
    p = Program(SOURCE.read_text(encoding="utf-8"), "strategy")
    def candle(t, opening, high, low, close):
        prices = [100 + side * x for x in (opening, high, low, close)]
        return dict(time=t, open=prices[0], high=max(prices), low=min(prices), close=prices[3], tick_volume=100)

    p.bar(candle(900, 2, 3, 1, 2), {})
    p.state.update(atr=2, trend=side, swings={side: (100 + side * 3.6, 100, False)},
                   smart_fast=100+side, smart_slow=100, smart_trend=100)
    signal, = p.bar(candle(1800, 2, 10, 1, 8), {})
    assert "Swing retest" in signal["reason"]
    assert signal["expires_at"] == 1800 + 13 * 900
    assert 2.95 < side * (signal["limit"] - 100) <= 3.82
    assert round(signal["limit"], 2) == signal["limit"]
    assert p.bar(candle(2700, 8, 12, 7, 11), {}) == []
    cancel, = p.bar(candle(3600, 11, 12, 2, 8), {})
    assert cancel["side"] == "cancel" and "retest" in cancel["reason"]
    assert p.state["setup"] is None
    assert p.bar(candle(4500, 8, 12, 2, 8), {}) == []


def test_no_historical_rearm_or_new_limit_with_open_position():
    p = continuation_program(True)
    assert p.bar(dict(time=1800, open=111, high=126, low=109, close=113, tick_volume=1000),
                 {"positions": [{"side": "sell", "lots": .1}]}) == []
    assert p.state["setup"] is None


@pytest.mark.parametrize("first,second,status", [(99, 101, "missed"), (101, 99, "expired")])
def test_expiring_pending_order_never_backfills(first, second, status):
    from chartfinance.research.simulator import Simulation
    sim = Simulation(dict(initial_cash=10000, model="tick", currency_conversion=1, volume=.1,
                          commission=0, slippage_points=0, swap_per_lot_per_day=0), {"point": .01})
    sim.signal(dict(time=0, side="buy", limit=100, sl=90, tp=110, breakeven=False, expires_at=1800), 900000)
    sim.tick(dict(time_msc=900000, bid=first-.1, ask=first))
    sim.tick(dict(time_msc=1800000, bid=second-.1, ask=second))
    assert sim.signals[0]["status"] == status
    assert not sim.trades and not sim.position and not sim.limit_order
