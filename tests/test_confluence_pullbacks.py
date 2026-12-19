"""Causal pullback recognition, using mirrored signed moves about 100."""
from pathlib import Path

import pytest

from chartfinance.research.program import Program

SOURCE = (Path(__file__).resolve().parents[1] / "examples/xauusd-m15-strategy.py").read_text(encoding="utf-8")


def candle(index, side, opening, high, low, close, closed=True, *, center=100):
    prices = [center + side * value for value in (opening, high, low, close)]
    return dict(time=index * 900, open=prices[0], high=max(prices), low=min(prices),
                close=prices[3], tick_volume=100, is_closed=closed)


def impulse(side, source=SOURCE, *, center=100, **params):
    if source == SOURCE:
        params.setdefault("entry_version", "V4")
    p = Program(source, "strategy", params)
    for i in range(1, 20):
        assert not p.bar(candle(i, side, 0, 1, -1, 0, center=center), {})
    assert not p.bar(candle(20, side, 1, 6, .5, 5, center=center), {})
    p.state.update(atr=2.5, smart_fast=center + 2.3 * side, smart_slow=center, smart_trend=center - side)
    return p


V3 = (Path(__file__).resolve().parents[1] / "backtests/confluence-v3/strategy.py").read_text(encoding="utf8")


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("version", ["V3", "V4"])
def test_recovery_break_does_not_erase_an_opposing_break_after_the_peak(side, version):
    p = Program(SOURCE, "strategy", {"entry_version": version})
    rows = ([(0, 1, -1, 0)] * 598
            + [(2.5, 3, 1.8 if i == 17 else 2, 2.5) for i in range(14, 20)]
            + [(2.5, 6, 2, 5)] + [(3, 3.2, 2, 2.5)] * 3
            + [(3, 3.5, 2.2, 2.6)] + [(3, 3.2, 2, 2.5)] * 2
            + [(2.5, 3, 1, 1.5)])
    for i, row in enumerate(rows, 1):
        assert not p.bar(candle(i, side, *row), {})
    assert p.state["broken"].side == -side and p.state["broken"].time == 612 * 900
    signals = p.bar(candle(613, side, 2.2, 4.5, 1, 4), {})
    assert p.state["broken"].side == side
    assert not signals
    assert not p.state.get("attempted")


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("atr,offset", [(2.5, .25), (2.50001, .26)])
def test_limit_moves_away_from_close_only_to_next_whole_cent(side, atr, offset):
    p = impulse(side, center=2200, entry_version="V3")
    p.state["atr"] = (14 * atr - 4) / 13
    signal, = p.bar(candle(21, side, 2.2, 4.5, 1, 3.68, center=2200), {})
    assert signal["limit"] == round(2200 + side * (3.68 - offset), 2)
    assert "feed time" in signal["reason"]


@pytest.mark.parametrize("side", [1, -1])
def test_break_before_peak_does_not_veto_and_future_prices_do_not_rewrite_entry(side):
    from chartfinance.research.worker import evaluate

    def decision(future):
        p = impulse(side, entry_version="V3")
        p.state["breaks"] = {-side: type("Break", (), {"time": 19 * 900})()}
        bar = candle(21, side, 2.2, 4.5, 1, 4)
        return evaluate(p, dict(bars=[bar, *future], signal_time=bar["time"]))["signals"]

    expected = decision([])
    assert len(expected) == 1
    for change in (-25, 25):
        assert decision([candle(22, side, 4, 6, 1, change)]) == expected


@pytest.mark.parametrize("side", [1, -1])
def test_wick_only_recovery_needs_a_stronger_body_in_v4(side):
    weak = candle(21, side, 3.8, 4.5, 1, 4)
    assert impulse(side, V3).bar(weak, {})
    assert impulse(side, entry_version="V3").bar(weak, {})
    p = impulse(side)
    assert not p.bar(weak, {})
    assert not p.state.get("attempted")


@pytest.mark.parametrize("side", [1, -1])
def test_delayed_recovery_requires_an_actual_recent_test_after_the_peak(side):
    test = candle(21, side, 4.5, 4.6, 1, 3.5)
    recovery = candle(22, side, 3.6, 5.2, 3.5, 5)
    for source in (V3, SOURCE):
        p = impulse(side, source)
        assert not p.bar(test, {})
        signals = p.bar(recovery, {})
        assert bool(signals) == (source == SOURCE)
        if signals:
            assert signals[0]["time"] == recovery["time"]
            assert signals[0]["side"] == ("buy" if side == 1 else "sell")
    # The breakout bar's own range cannot serve as a correction.
    assert not impulse(side).bar({**recovery, "time": 21 * 900}, {})
    p = impulse(side)
    assert not p.bar(test, {})
    assert not p.bar({**recovery, "time": 23 * 900}, {})


@pytest.mark.parametrize("side", [1, -1])
def test_gap_across_the_only_level_does_not_count_as_a_trade_there(side):
    p = impulse(side)
    # The breakout is near 1. The first bar stays above it and under EMA21,
    # then the next one gaps above EMA21 without touching its band.
    p.state["smart_fast"] = 100 + side * 3.4
    assert not p.bar(candle(21, side, 2.3, 2.4, 2, 2.2), {})
    assert not p.bar(candle(22, side, 4.4, 5.9, 4.3, 5.7), {})


@pytest.mark.parametrize("side", [1, -1])
def test_reclaim_arms_once_only_after_close(side):
    p = impulse(side)
    bar = candle(21, side, 2.2, 4.5, 1, 4)
    preview = impulse(side)
    assert not preview.bar({**bar, "is_closed": False}, {})
    assert "attempted" not in preview.state
    signal, = p.bar(bar, {})
    assert signal["side"] == ("buy" if side == 1 else "sell")
    assert "Confirmed pullback" in signal["reason"]
    offset = side * (bar["close"] - signal["limit"])
    assert .1 * p.state["atr"] <= offset < .1 * p.state["atr"] + .01
    assert side * (signal["limit"] - signal["sl"]) > 0
    assert side * (signal["tp"] - signal["limit"]) > 0
    assert signal["expires_at"] == 34 * 900
    assert not p.bar(candle(22, side, 4, 5, 1, 4), {"last_limit_fill_signal_time": bar["time"]})
    assert p.state["plan"] is None
    assert not p.bar(candle(23, side, 2.2, 4.5, 1, 4), {})


@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("failure", ["weak_close", "lost_origin", "opposite_swing", "exhaustion",
                                     "trend_loss", "stale", "open_position", "no_room"])
def test_vetoes_before_submission(side, failure):
    p = impulse(side)
    portfolio = {}
    bar = candle(21, side, 2.2, 4.5, 1, 4)
    if failure == "weak_close":
        bar = candle(21, side, 2.2, 6.5, 1, 3)
    if failure == "lost_origin":
        bar = candle(21, side, 2.2, 4.5, -2, 4)
    if failure == "opposite_swing":
        p.state["breaks"] = {-side: type("Break", (), {"side": -side, "time": bar["time"]})()}
    if failure == "exhaustion":
        assert not p.bar(candle(21, side, 5.5, 5.6, 1.1, 1.2), {})
        bar = candle(22, side, 2.2, 4.5, 1, 4)
    if failure == "trend_loss":
        p.state["smart_fast"] = 100 - side
    if failure == "stale":
        bar["time"] += 9 * 900
    if failure == "open_position":
        portfolio["position"] = side * .1
    if failure == "no_room":
        center = 100 + 5 * side
        p.state["smart_zones"] = [(-side, center-.5, center+.5, center)]
    assert not p.bar(bar, portfolio)
    assert not p.state.get("plan")


@pytest.mark.parametrize("side", [1, -1])
def test_pending_withdrawn_on_trend_failure_or_expiration(side):
    for expire in (True, False):
        p = impulse(side, expiryBars=1 if expire else 12)
        assert p.bar(candle(21, side, 2.2, 4.5, 1, 4), {})
        if not expire:
            p.state["smart_fast"] = 100 - side
        cancel, = p.bar(candle(22, side, 4, 4.5, 4, 4.2), {})
        assert cancel["side"] == "cancel"
        assert ("expired" if expire else "reversal") in cancel["reason"]
        assert not p.state.get("plan")


def test_a_leg_observed_while_occupied_cannot_arm_after_the_position_closes():
    p = impulse(1)
    assert not p.bar(candle(21, 1, 2.2, 4.5, 1, 4), {"position": .1})
    assert p.state["candidate"] and not p.state.get("plan")
    assert not p.bar(candle(22, 1, 2.2, 4.5, 1, 4), {})
    assert not p.bar(candle(23, 1, 2.2, 4.5, 1, 4), {})
    assert not p.state.get("plan")


@pytest.mark.parametrize("version", ["V3", "V4"])
def test_standalone_variant_keeps_v2_order_sequence(version):
    from chartfinance.mt5.fixture import FixtureSource
    old = Path(__file__).resolve().parents[1] / "backtests/confluence-v2/strategy.py"
    bars = FixtureSource().bars("XAUUSD", "M15", None, None, 601, now=1795003200)

    def orders(source):
        params = {"combined": False}
        if source == SOURCE:
            params["entry_version"] = version
        p = Program(source, "strategy", params)
        return [signal for b in bars for signal in p.bar(b, {})]

    expected = orders(old.read_text(encoding="utf-8"))
    for signal in expected:
        signal["reason"] = signal["reason"].replace(" UTC", " (feed time, bar open)")
    assert expected and orders(SOURCE) == expected
