from pathlib import Path
from types import SimpleNamespace
import runpy

import pytest

from chartfinance.research.program import Program
from chartfinance.research.sdk import Series
from test_confluence_pullbacks import SOURCE, candle, impulse

rules = runpy.run_path(str(Path(__file__).resolve().parents[1] / "backtests/entry-filters/filters.py"))
variant = rules["variant"]


@pytest.mark.parametrize("side", [1, -1])
def test_thin_activity_consumes_once_without_a_phantom_candidate(side):
    p = impulse(side, variant(SOURCE, "activity"))
    recovery = candle(21, side, 2.2, 4.5, 1, 4)
    assert impulse(side, entry_version="V3").bar(recovery, {})
    assert not p.bar({**recovery, "tick_volume":49}, {})
    assert p.state["filter_check"][3:5] == (.49, True)
    assert p.state["attempted"] == (side,20*900)
    assert not p.state.get("candidate") and not p.state.get("plan")
    assert not p.bar({**recovery, "time":22*900}, {})
    assert not p.bar(candle(23, side, 4, 8, 3, 7), {})
    new, = p.bar(candle(24, side, 4, 6.5, 2, 6), {})
    assert new["side"] == ("buy" if side>0 else "sell")
    assert p.state["attempted"] == (side,23*900)


@pytest.mark.parametrize("label", rules["FILTERS"])
def test_filter_uses_completed_causal_prefix(label):
    source = variant(SOURCE, label)
    bar = candle(21, 1, 2.2, 4.5, 1, 4)
    preview = impulse(1, source)
    assert not preview.bar({**bar, "is_closed":False}, {})
    assert "filter_check" not in preview.state
    results = []
    for end in (10,-10):
        p = impulse(1, source)
        output = p.bar(bar,{})
        check = p.state["filter_check"]
        assert bool(output) == (not check[4])
        p.bar(candle(22, 1, 4, 8, 1, end),{})
        results.append((output,check))
    assert results[0] == results[1]


@pytest.mark.parametrize("side", [1,-1])
def test_veto_thresholds_mirror_sides_and_use_prior_atr(side):
    ctx = SimpleNamespace(state=dict(smart_fast=100,smart_slow=100,smart_trend=100),
                          close=Series([100]*13),parameters=SimpleNamespace(estimatedCost=.5))
    bar = SimpleNamespace(close=100+side*3,high=102,low=98)
    plan = (0,side,100,100-side,101,100+side*2.5)

    def check(name, atr=2):
        f = Program(variant(SOURCE,name),"strategy").on_bar.__globals__["filter_value"]
        return f(ctx,bar,atr,side,plan)

    assert check("efficiency") == (0, True)
    assert check("alignment") == (0, True)
    assert check("stretch") == (1.5, False)
    assert check("room") == (2, False)
    assert check("shock", (13*2+4)/14) == (2,False)
    assert check("shock", (13*1.99+4)/14)[1]
    ctx.state["smart_trend"] -= side
    assert not check("alignment")[1]
    ctx.parameters.estimatedCost = .51
    assert check("room")[1]


def test_no_filter_is_byte_identical():
    assert variant(SOURCE, "current") == SOURCE
    with pytest.raises(ValueError):
        variant(SOURCE, "other")
