"""Regression tests for the offline M15 exit experiment."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from chartfinance.research.program import Program
from test_confluence_pullbacks import SOURCE, impulse, candle
from test_entry_execution import pending_limit

RULE = Path(__file__).resolve().parents[1] / "backtests/exit-review/exit_rule.py"
EXPERIMENT = SOURCE + "\n" + RULE.read_text(encoding="utf8")


@pytest.mark.parametrize("side", [1, -1])
def test_even_the_first_closed_bar_after_fill_is_checked(side):
    for closed in (False, True):
        p = impulse(side, EXPERIMENT)
        plan, = p.bar(candle(21, side, 2.2, 4.5, 1, 4), {})
        p.state["smart_fast"] = 100 - side
        result = p.bar(candle(22, side, 4, 4.5, 3, 4, closed=closed),
                       {"position": .1*side, "last_limit_fill_signal_time": plan["time"]})
        if closed:
            exit_signal, = result
            assert exit_signal["side"] == "close" and exit_signal["reason"] == "trend lost"
        else:
            assert result == []


@pytest.mark.parametrize("side", [1, -1])
def test_hold_needs_no_fresh_entry_and_only_new_break_counts(side):
    p = Program(EXPERIMENT, "strategy")
    veto = p.on_bar.__globals__["invalidation"]
    state = dict(smart_fast=100 + side*2, smart_slow=100, smart_trend=100-side*2, atr=2)
    bar = SimpleNamespace(time=900, open=100+side*3.5, close=100+side)
    state["broken"] = SimpleNamespace(side=-side, time=0)
    assert veto(state, bar, side) is None
    bar.open += side*.01
    assert veto(state, bar, side) == "adverse body"
    state["broken"].time = bar.time
    assert veto(state, bar, side) == "opposite break"
    bar.close = 100 - side
    assert veto(state, bar, side) == "EMA55 crossed"


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("gap", ["stop", "target", "close"])
def test_next_tick_market_exit_respects_protective_priority(side, gap):
    sim = pending_limit(side, slippage=5, commission=3.5)
    sim.tick(dict(time_msc=900000, bid=99.9, ask=100.1))
    long = side == "buy"
    sim.tick(dict(time_msc=900010, bid=99.9 if long else 100, ask=100 if long else 100.1))
    sim.signal(dict(time=900, side="close"), 1800000)
    assert sim.position and not sim.trades
    mark = {"stop":98 if long else 102, "target":104 if long else 96, "close":100}[gap]
    sim.tick(dict(time_msc=1800100, bid=mark if long else mark-.2, ask=mark+.2 if long else mark))
    t, = sim.trades
    assert t["exit_reason"] == gap and t["exit_time_msc"] == 1800100
    assert t["exit_price"] == pytest.approx(mark if gap == "target" else mark + (-.05 if long else .05))
    assert sim.signals[-1]["status"] == ("filled" if gap == "close" else "no_position")
    assert not sim.position
