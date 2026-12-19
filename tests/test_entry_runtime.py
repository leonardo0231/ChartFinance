"""Offline checks at the XAUUSD M15 closed-bar and timed-limit boundaries."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from chartfinance.market import Market
from chartfinance.trading import Trading, TradeError
from chartfinance.trading import broker
from test_trading import Native


CLOSE = 1_800_000_000


@pytest.mark.parametrize("lag,expected", [(-1, []), (0, [CLOSE - 900]), (11, [])])
def test_listener_requires_elapsed_and_fresh_m15_close(tmp_path, lag, expected):
    async def run():
        clock = CLOSE - 1
        market = Market(tmp_path / "fixture.sqlite", clock=lambda: clock)
        channel = market._get_channel("XAUUSD", "M15")
        await market._poll_once(channel)
        events = []

        async def listener(symbol, timeframe, bar, key):
            events.append(bar["time"])

        market.add_closed_listener(listener)
        # The provider has rolled to the next bar, possibly ahead of our clock.
        channel.fixture_time = CLOSE
        clock = CLOSE + lag
        await market._poll_once(channel)
        await market._poll_once(channel)
        await asyncio.gather(*market.listener_tasks)
        assert events == expected
        if lag < 0:
            clock = CLOSE
            await market._poll_once(channel)
            await market._poll_once(channel)
            await asyncio.gather(*market.listener_tasks)
            assert events == [CLOSE - 900]

    asyncio.run(run())


def test_strategy_history_requires_600_prior_closes_at_each_decision(tmp_path):
    market = Market(tmp_path / "fixture.sqlite", clock=lambda: CLOSE)
    deployment = dict(symbol="XAUUSD", timeframe="M15", revision_id="gold")
    research = SimpleNamespace(get_revision=lambda _: {"manifest": {"warmup_bars": 600}})
    trading = Trading(tmp_path / "fixture.sqlite", market, research)
    end = CLOSE - 900 + 1
    bars = asyncio.run(trading._strategy_bars(deployment, end=end))
    assert len(bars) >= 601 and bars[-1]["time"] == CLOSE - 900
    # During warmup a provider may mark a future bar closed ahead of the clock.
    market.bars = AsyncMock(return_value={"bars": bars + [{"time": CLOSE, "is_closed": True}]})
    assert asyncio.run(trading._strategy_bars(deployment)) == bars
    market.bars = AsyncMock(return_value={"bars": bars[-601:]})
    assert asyncio.run(trading._strategy_bars(deployment, end=end)) == bars[-601:]
    market.bars = AsyncMock(return_value={"bars": bars[-601:]})
    assert asyncio.run(trading._strategy_bars(deployment, end=end)) == bars[-601:]
    # A cache miss can leave a valid last candle but too little prior history.
    market.bars = AsyncMock(return_value={"bars": bars[-600:]})
    with pytest.raises(TradeError) as exc:
        asyncio.run(trading._strategy_bars(deployment, end=end))
    assert exc.value.code == "INCOMPLETE_WARMUP"
    # Explicit chart attachments evaluate their own history, independently.
    assert asyncio.run(trading._strategy_bars(deployment, end=end, chart_only=True)) == bars[-600:]


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("offset", [-18000, 7200])
def test_timed_limit_needs_a_quote_at_or_after_broker_close(monkeypatch, side, offset):
    class Terminal(Native):
        TRADE_ACTION_PENDING, ORDER_TYPE_BUY_LIMIT, ORDER_TYPE_SELL_LIMIT, ORDER_TIME_SPECIFIED = 5, 2, 3, 2

        def symbol_info(self, symbol):
            instrument = super().symbol_info(symbol)
            instrument.expiration_mode = 4
            return instrument

        def symbol_info_tick(self, symbol):
            return SimpleNamespace(time_msc=self.stamp, bid=2650, ask=2650.2)

    monkeypatch.setattr(broker, "time", lambda: CLOSE + 1)
    terminal = Terminal()
    account = broker.account_key(terminal.account.login, terminal.account.server, terminal.account.trade_mode)
    close = CLOSE + offset
    direction = 1 if side == "buy" else -1
    intent = dict(symbol="XAUUSD", side=side, lots=.01, signal_bar=close-900, signal_expiration=close+10800,
                  signal_limit=2650-direction, sl=2650-2*direction, tp=2650+2*direction)

    def prepare(stamp):
        terminal.stamp = stamp
        return broker.prepare_order(terminal, account, intent, comment="test", estimates=False, time_offset=offset)

    assert prepare(close * 1000)[0]["price"] == intent["signal_limit"]
    with pytest.raises(TradeError) as exc:
        prepare(close * 1000 - 1)
    assert exc.value.code == "STALE_QUOTE"
    assert not terminal.sent


@pytest.mark.parametrize("difference", [{}, {"time": 0}, {"side": "sell", "sl": 101, "tp": 97},
                                        {"limit": 99.02}, {"sl": 97}, {"tp": 102}, {"expires_at": 13500}])
def test_recalculated_historical_plan_can_only_confirm_its_own_resting_limit(tmp_path, difference):
    plan = dict(side="buy", time=900, limit=99, sl=98.001, tp=101, expires_at=12600)
    research = SimpleNamespace(evaluate_revision=AsyncMock(return_value={"signals": [{**plan, **difference}]}))
    trading = Trading(tmp_path / "fixture.sqlite", None, research)
    arm = SimpleNamespace(binding=SimpleNamespace(account="demo"),
                          deployment=dict(symbol="XAUUSD", timeframe="M15", revision_id="gold", parameters={}))
    trading._armed["test"] = arm
    target = dict(symbol="XAUUSD", ticket=12, type=2, price_open=99, sl=98, tp=101, time_expiration=12600)
    trading.ledger.demo_limits = lambda *_: [dict(status="PLACED", order_ticket="12", bar_time=900, fill_lots=0)]
    trading._reconcile = AsyncMock(return_value={"orders": [target], "positions": []})
    trading._instrument = AsyncMock(return_value={"tick_size": .01})
    trading._record_signal = AsyncMock()
    asyncio.run(trading._demo_limit_close("test", arm, [{"time": 1800}], CLOSE, {}))
    if not difference:
        trading._record_signal.assert_not_awaited()
    else:
        trading._record_signal.assert_awaited_once()
        call = trading._record_signal.await_args
        assert call.args[2]["side"] == "cancel"
        assert call.kwargs["change"]["operation"] == "pending_cancel"
        assert not call.kwargs["replace"]
