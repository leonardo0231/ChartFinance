"""Causal, side-symmetric confirmation and executable liquidation marks."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from chartfinance.research.program import Program
from test_confluence_pullbacks import SOURCE, candle, impulse

HERE = Path(__file__).resolve().parents[1] / "backtests/confirmed-exit"
RULE = SOURCE + "\n" + (HERE/"confirmed_rule.py").read_text(encoding="utf8")


def inputs(side):
    review = Program(RULE, "strategy").on_bar.__globals__["review_position"]
    state = dict(smart_slow=100, smart_fast=100+side, smart_trend=100-side*3, atr=2)

    def bar(t, close=1, body=-3):
        return SimpleNamespace(time=t, close=100+side*close, open=100+side*(close-body))

    return review, state, bar


@pytest.mark.parametrize("side", [1,-1])
def test_confirmation_depends_on_second_mark(side):
    review, state, bar = inputs(side)
    assert review(state, bar(900), side, 0, 3) is None
    assert review(state, bar(1800), side, 0, 2) is None
    assert review(state, bar(2700), side, 0, 0) == "nonprofit | two weak closes"
    assert review(state, bar(3600, -1), side, 0, 2) is None
    assert review(state, bar(4500, -1), side, 0, 2) == "profit | two EMA55 closes"


@pytest.mark.parametrize("side", [1,-1])
def test_no_carry_over_and_break_has_priority(side):
    review, state, bar = inputs(side)
    state["breaks"] = {-side:SimpleNamespace(time=0)}
    assert review(state, bar(900), side, 0, -1) is None
    assert review(state, bar(2700), side, 0, -1) is None
    assert review(state, bar(3600), side, 1800, -1) is None
    assert review(state, bar(4500, body=0), side, 1800, -1) is None
    assert review(state, bar(5400), side, 1800, -1) is None
    state["breaks"][-side].time = 6300
    assert review(state, bar(6300), side, 1800, -1) == "nonprofit | opposing break"
    assert review(state, bar(6300), side, 1800, 1) == "profit | opposing break"


@pytest.mark.parametrize("side", [1,-1])
def test_first_fill_bar_is_eligible_but_provisional_bar_is_not(side):
    for closed in (False, True):
        p = impulse(side, RULE)
        order, = p.bar(candle(21, side, 2.2, 4.5, 1, 4), {})
        p.state["smart_fast"] = 100-side
        account = dict(position=.1*side, last_limit_fill_signal_time=order["time"], liquidation_pnl=-1)
        assert not p.bar(candle(22, side, 4, 4.5, 3, 4, closed=closed), account)
        assert ("exit_observation" in p.state) == closed
        if closed:
            p.state["smart_fast"] = 100-side
            result, = p.bar(candle(23, side, 4, 4.5, 3, 4), account)
            assert result["side"] == "close" and result["reason"] == "nonprofit | two weak closes"


@pytest.mark.parametrize("side", [1,-1])
def test_mark_includes_both_fees_and_exit_slippage(side):
    spec = importlib.util.spec_from_file_location("confirmed_marks", HERE/"marks.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sim = module.MarkedSimulation(dict(model="tick", initial_cash=10000, currency_conversion=1, volume=.1,
                                  commission=3.5, slippage_points=5, swap_per_lot_per_day=0),
                                  dict(point=.01, contract_size=100))
    sim.signal(dict(time=0,side="buy" if side>0 else "sell",limit=100,sl=100-side,tp=100+side*3,
                    tp1=100+side,breakeven=True,rr=3,expires_at=1800),900000)
    sim.tick(dict(time_msc=900001,bid=99.9,ask=100.1))
    sim.tick(dict(time_msc=900002,bid=99.9 if side>0 else 100,ask=100 if side>0 else 100.1))
    sim.tick(dict(time_msc=900003,bid=100.1 if side>0 else 99.8,ask=100.2 if side>0 else 99.9))
    assert sim.portfolio()["liquidation_pnl"] == pytest.approx(-.2)
