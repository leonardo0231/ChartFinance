import pytest

from chartfinance.research.simulator import Simulation


def pending_limit(side, *, slippage=0, commission=0, expires_at=1800):
    sim = Simulation(
        dict(initial_cash=10000, model="tick", currency_conversion=1, volume=.1,
             commission=commission, slippage_points=slippage, swap_per_lot_per_day=0),
        dict(point=.01, contract_size=100),
    )
    sign = 1 if side == "buy" else -1
    event = dict(time=0, side=side, limit=100, sl=100 - sign, tp=100 + 3 * sign,
                 tp1=100 + sign, breakeven=True, rr=3)
    if expires_at is not None:
        event["expires_at"] = expires_at
    sim.signal(event, 900000)
    return sim


@pytest.mark.parametrize("side,bid,ask", [("buy", 97.77, 98), ("sell", 102, 102.23)])
@pytest.mark.parametrize("slippage,commission,net", [(0, 0, -2.30), (5, 3.5, -4.00)])
def test_resting_limit_gapping_through_stop_closes_on_first_touch(side, bid, ask, slippage, commission, net):
    sim = pending_limit(side, slippage=slippage, commission=commission)
    sim.tick(dict(time_msc=900000, bid=99.9, ask=100.1))
    assert sim.limit_order is not None and not sim.position
    sim.tick(dict(time_msc=900001, bid=bid, ask=ask, sequence=1))
    assert sim.signals[0]["status"] == "filled"
    assert sim.last_limit_fill_signal_time == 0
    assert not sim.position and not sim.limit_order
    trade, = sim.trades
    assert trade["exit_reason"] == "stop"
    assert trade["entry_time_msc"] == trade["exit_time_msc"] == 900001
    assert trade["entry_sequence"] == trade["exit_sequence"] == 1
    assert trade["pnl"] == pytest.approx(net)
    assert trade["commission"] == pytest.approx(2 * .1 * commission)
    assert sim.cash == pytest.approx(10000 + net)
    assert sim.max_drawdown == pytest.approx(-net)


@pytest.mark.parametrize("expires_at,status", [(1800, "missed"), (None, "invalid_price_levels")])
def test_already_crossed_stop_on_submission_does_not_create_a_fill(expires_at, status):
    sim = pending_limit("buy", expires_at=expires_at)
    sim.tick(dict(time_msc=900000, bid=97.77, ask=98))
    assert sim.signals[0]["status"] == status
    assert not sim.trades and not sim.position


@pytest.mark.parametrize("time_msc,sequence", [(900100, 2), (900501, 0), (900501, 1)])
def test_bad_quote_order_cannot_trigger_a_retroactive_stop(time_msc, sequence):
    sim = pending_limit("buy")
    sim.tick(dict(time_msc=900500, bid=100, ask=100.1, sequence=0))
    sim.tick(dict(time_msc=900501, bid=99.8, ask=99.9, sequence=1))
    with pytest.raises(ValueError, match="tick order"):
        sim.tick(dict(time_msc=time_msc, bid=98, ask=98.1, sequence=sequence))
    assert not sim.trades and sim.position
    sim.tick(dict(time_msc=900501, bid=98, ask=98.1, sequence=2))
    trade, = sim.trades
    assert (trade["entry_sequence"], trade["exit_sequence"]) == (1, 2)
