import asyncio
from time import time
from types import SimpleNamespace

import pytest

from chartfinance.market import Market
from chartfinance.storage import migrate, write_workspace
from chartfinance.trading import TradeError, Trading
from chartfinance.trading.broker import MAGIC


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "test.sqlite3"
    migrate(path)
    return path


def test_paper_fill_close_and_idempotency(database):
    async def run():
        market = Market(database)
        trading = Trading(database, market, None)
        await market.start()
        await trading.start()
        try:
            body = {"symbol": "EURUSD", "side": "buy", "lots": 0.01}
            with pytest.raises(TradeError, match="Switch to Paper"):
                await trading.preview(body)
            await trading.set_mode({"mode": "Paper"})
            with pytest.raises(TradeError, match="Volume must be"):
                await trading.preview({**body, "lots": 0.011})
            preview = await trading.preview(body)
            payload = {"preview_id": preview["id"]}
            first = await trading.submit(payload, "open")
            second = await trading.submit(payload, "open")
            assert first["id"] == second["id"]
            with pytest.raises(TradeError, match="different order request"):
                await trading.submit({"preview_id": "unknown"}, "open")
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            fill = await trading.intent(first["id"])
            assert fill["status"] == "FILLED"
            assert fill["fill_price"] == fill["quote"]["ask"]
            position, = await trading.positions()
            assert position["lots"] == .01
            preview = await trading.preview({**body, "side": "sell", "position_ticket": position["ticket"]})
            close = await trading.submit({"preview_id": preview["id"]}, "close")
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            fill = await trading.intent(close["id"])
            assert fill["status"] == "FILLED"
            assert fill["fill_price"] == fill["quote"]["bid"]
            assert await trading.positions() == []
        finally:
            await trading.stop()
            await market.stop()

    asyncio.run(run())


class Record(SimpleNamespace):
    def _asdict(self):
        return vars(self)


class Native:
    SYMBOL_TRADE_EXECUTION_MARKET = 2
    ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
    ORDER_TYPE_BUY = POSITION_TYPE_BUY = 0
    ORDER_TYPE_SELL = POSITION_TYPE_SELL = 1
    TRADE_ACTION_DEAL, ORDER_TIME_GTC = 1, 0

    def __init__(self):
        self.account = Record(login=102345, server="DemoServer", trade_mode=0, trade_allowed=True, trade_expert=True, currency="USD")
        self.terminal = Record(connected=True, trade_allowed=True, tradeapi_disabled=False)
        self.sent = []
        self.history_deals = []
        self.history_orders = []
        self.filter_history = False
        self.positions = []
        self.send_outcome = 10012
        self.check_outcome = 0
        self.check_delay = None
        self.thread_gate = None

    def account_info(self):
        return self.account

    def terminal_info(self):
        return self.terminal

    def positions_get(self):
        return tuple(self.positions)

    def orders_get(self):
        return ()

    def history_deals_get(self, start=None, end=None, *, ticket=None):
        if ticket is not None:
            return tuple(row for row in self.history_deals if row.order == ticket)
        return tuple(row for row in self.history_deals if not self.filter_history or start.timestamp() <= row.time_msc / 1000 <= end.timestamp())

    def history_orders_get(self, start=None, end=None, *, ticket=None):
        if ticket is not None:
            return tuple(row for row in self.history_orders if row.ticket == ticket)
        return tuple(self.history_orders)

    def symbol_info(self, symbol):
        return Record(visible=True, trade_mode=4, volume_min=.01, volume_max=100, volume_step=.01, trade_stops_level=0,
                      trade_tick_size=.00001, point=.00001, digits=5, trade_exemode=self.SYMBOL_TRADE_EXECUTION_MARKET,
                      filling_mode=1)

    def symbol_info_tick(self, symbol):
        return Record(time_msc=int(time() * 1000), bid=1.15, ask=1.1501)

    def order_check(self, request):
        if self.check_delay:
            self.check_delay.set()
            assert self.thread_gate.wait(4)
        return Record(retcode=self.check_outcome, comment="Market closed" if self.check_outcome else "Done")

    def order_calc_margin(self, *args):
        return 100.0

    def order_calc_profit(self, *args):
        return -.1

    def order_send(self, request):
        self.sent.append(request)
        if self.send_outcome == 10012:
            return Record(retcode=10012, comment="Timeout", order=0, deal=0, price=0, volume=0, request_id=7)
        return Record(retcode=self.send_outcome, comment="Done", order=321, deal=323, price=request.get("price", 1.1501),
                      volume=request["volume"] if self.send_outcome == 10009 else request["volume"] / 2, request_id=9)


class FakeMarket:
    def __init__(self):
        self.native = Native()
        self.listener = None
        self.serial = asyncio.Lock()
        self.identity = {"connected": True, "generation": 1, "account_type": "Demo", "account": "••••2345",
                         "connection_key": "mt5:demo:DemoServer", "login": 102345, "server": "DemoServer", "trade_mode": 0}

    async def connection(self):
        return dict(self.identity)

    def add_closed_listener(self, listener):
        self.listener = listener

    async def mt5_call(self, fn, *, priority=0, timeout=10):
        async with self.serial:
            return await asyncio.to_thread(fn, self.native)

    async def watch(self, symbol, timeframe):
        return lambda: None

    async def bars(self, symbol, timeframe, end=None, limit=600):
        return {"bars": [{"time": stamp, "is_closed": True} for stamp in (100, 160, 220) if stamp < (end or 220)]}

    async def quote(self, symbol):
        return {**self.native.symbol_info_tick(symbol)._asdict(), "connection_key": self.identity["connection_key"]}

    async def symbols(self, pattern):
        return [{"symbol": "EURUSD", "volume_min": .01, "volume_max": 100, "volume_step": .01}]


async def demo_preview(trading):
    await trading.set_mode({"mode": "Demo", "account": "102345"})
    return await trading.preview({"symbol": "EURUSD", "side": "buy", "lots": .10})


def test_ambiguous_send_never_retries_and_reconciles(database):
    async def run():
        market = FakeMarket()
        trading = Trading(database, market, None)
        await trading.start()
        try:
            preview = await demo_preview(trading)
            body = {"preview_id": preview["id"]}
            queued = await trading.submit(body, "single-send")
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            assert (await trading.intent(queued["id"]))["status"] == "UNKNOWN"
            assert (await trading.status())["mode"] == "Research"
            assert (await trading.submit(body, "single-send"))["id"] == queued["id"]
            assert len(market.native.sent) == 1
            request = market.native.sent[0]
            assert "price" not in request
            assert request["magic"] == MAGIC
            native = market.native
            prior = int(time()) - 10 * 86400
            trading.ledger.write("UPDATE order_intent SET created_at=?,submitted_at=? WHERE id=?", (prior, prior, queued["id"]))
            native.history_deals.append(Record(ticket=19, order=18, comment=request["comment"], magic=MAGIC,
                                                symbol="EURUSD", volume=.1, price=1.15, position_id=21, time_msc=prior * 1000))
            native.filter_history = True
            await trading.set_mode({"mode": "Demo", "account": "102345"})
            reconciled = await trading.intent(queued["id"])
            assert reconciled["status"] == "FILLED"
            assert reconciled["deal_ticket"] == "19"
            assert len(native.sent) == 1
        finally:
            await trading.stop()

    asyncio.run(run())


def test_emergency_stop_invalidates_request_waiting_in_native_validation(database):
    from threading import Event

    async def run():
        market = FakeMarket()
        trading = Trading(database, market, None)
        await trading.start()
        try:
            preview = await demo_preview(trading)
            native = market.native
            native.check_delay, native.thread_gate = Event(), Event()
            queued = await trading.submit({"preview_id": preview["id"]}, "delayed")
            assert await asyncio.to_thread(native.check_delay.wait, 3)
            await trading.disarm()
            native.thread_gate.set()
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            assert (await trading.intent(queued["id"]))["status"] == "CANCELED"
            assert not native.sent
        finally:
            if market.native.thread_gate:
                market.native.thread_gate.set()
            await trading.stop()

    asyncio.run(run())


def test_account_change_before_send_disarms_and_rejects(database):
    async def run():
        market = FakeMarket()
        trading = Trading(database, market, None)
        await trading.start()
        try:
            preview = await demo_preview(trading)
            # Native terminal sees the new account before the next market heartbeat.
            market.native.account.login = 102346
            order = await trading.submit({"preview_id": preview["id"]}, "changed")
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            assert (await trading.intent(order["id"]))["status"] == "REJECTED"
            assert (await trading.status())["mode"] == "Research"
            assert not market.native.sent
        finally:
            await trading.stop()

    asyncio.run(run())


def test_partial_fill_is_retained_on_reconciliation(database):
    async def run():
        market = FakeMarket()
        trading = Trading(database, market, None)
        await trading.start()
        try:
            preview = await demo_preview(trading)
            native = market.native
            native.send_outcome = 10010
            order = await trading.submit({"preview_id": preview["id"]}, "partial")
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            partial = await trading.intent(order["id"])
            assert partial["status"] == "PARTIAL" and partial["fill_lots"] == pytest.approx(.05)
            with pytest.raises(TradeError, match="outstanding broker orders"):
                await trading.preview({"symbol": "EURUSD", "side": "buy", "lots": .01})
            comment = native.sent[0]["comment"]
            native.history_deals.append(Record(ticket=323, order=321, comment=comment, magic=MAGIC, symbol="EURUSD",
                                                volume=.05, price=1.1501, position_id=17, time_msc=int(time() * 1000),
                                                type=0, profit=0, commission=0, swap=0, fee=0))
            native.history_orders.append(Record(ticket=321, state=2, comment=comment, magic=MAGIC, symbol="EURUSD"))
            await trading.set_mode({"mode": "Demo", "account": "102345"})
            canceled = await trading.intent(order["id"])
            assert canceled["status"] == "CANCELED" and canceled["fill_lots"] == pytest.approx(.05)
        finally:
            await trading.stop()

    asyncio.run(run())


def test_demo_sell_and_ticket_close_validate_closed_market(database):
    async def run():
        market = FakeMarket()
        trading = Trading(database, market, None)
        await trading.start()
        try:
            native = market.native
            await trading.set_mode({"mode": "Demo", "account": "102345"})
            native.check_outcome = 10018
            sell = {"symbol": "EURUSD", "side": "sell", "lots": .1}
            with pytest.raises(TradeError, match="Market closed"):
                await trading.preview(sell)
            assert not native.sent
            native.check_outcome = 0
            native.send_outcome = 10009
            preview = await trading.preview(sell)
            opened = await trading.submit({"preview_id": preview["id"]}, "manual-sell")
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            assert (await trading.intent(opened["id"]))["status"] == "FILLED"
            assert native.sent[0]["type"] == native.ORDER_TYPE_SELL
            native.positions.append(Record(ticket=4321, identifier=4321, symbol="EURUSD", type=native.POSITION_TYPE_SELL,
                                           volume=.1, price_open=1.15, profit=0, swap=0, sl=0, tp=0, time=int(time())))
            with pytest.raises(TradeError, match="position or its available volume changed"):
                await trading.preview({**sell, "position_ticket": "4321"})
            preview = await trading.preview({**sell, "side": "buy", "position_ticket": "4321"})
            close = await trading.submit({"preview_id": preview["id"]}, "manual-ticket-close")
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            assert (await trading.intent(close["id"]))["status"] == "FILLED"
            assert native.sent[1]["position"] == 4321
            assert native.sent[1]["type"] == native.ORDER_TYPE_BUY
        finally:
            await trading.stop()

    asyncio.run(run())


class FakeStrategy:
    def get_revision(self, key):
        assert key == "frozen"
        return {"id": key, "manifest": {"kind": "strategy", "warmup_bars": 1}}

    async def warmup_revision(self, key, bars, parameters):
        assert bars == [{"time": 100, "is_closed": True}, {"time": 160, "is_closed": True}]

    async def evaluate_revision(self, key, bars, parameters, *, signal_time, portfolio):
        assert signal_time == bars[-1]["time"] == 220
        return {"signals": [{"time": signal_time, "side": "buy", "reason": "Test signal"}], "diagnostics": []}


def test_deployment_submits_one_candidate_and_restarts_disarmed(database):
    async def run():
        market = FakeMarket()
        trading = Trading(database, market, FakeStrategy())
        await trading.start()
        try:
            await trading.set_mode({"mode": "Demo", "account": "102345"})
            deployment = await trading.deploy({"revision_id": "frozen", "symbol": "EURUSD", "timeframe": "M1",
                                                "policy": "execute", "lots": .01})
            await trading.arm(deployment["id"], {"account": "102345", "confirmation": "ARM DEMO"})
            market.native.send_outcome = 10009
            for _ in range(2):
                await market.listener("EURUSD", "M1", {"time": 220, "is_closed": True}, market.identity["connection_key"])
            await asyncio.wait_for(trading._closes.join(), timeout=4)
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            signal, = await trading.signals()
            assert signal["order_status"] == "FILLED" and signal["fill_lots"] == .01
            assert len(market.native.sent) == 1
        finally:
            await trading.stop()
        restarted = Trading(database, market, FakeStrategy())
        await restarted.start()
        try:
            assert (await restarted.status())["mode"] == "Research"
            row, = await restarted.deployments()
            assert row["id"] == deployment["id"] and not row["armed"]
            await market.listener("EURUSD", "M1", {"time": 220, "is_closed": True}, market.identity["connection_key"])
            assert len(market.native.sent) == 1
        finally:
            await restarted.stop()

    asyncio.run(run())


def test_xauusd_deployment_records_limits_as_alerts_only(database):
    class GoldMarket(FakeMarket):
        async def symbols(self, pattern):
            return [{"symbol": "XAUUSD", "volume_min": .01, "volume_max": 100, "volume_step": .01}]

    class GoldStrategy(FakeStrategy):
        def get_revision(self, key):
            return {**super().get_revision(key), "script_id": "xauusd-m15-strategy"}

        async def evaluate_revision(self, key, bars, parameters, *, signal_time, portfolio):
            assert parameters == {"combined": True}
            return {"signals": [{"time": signal_time, "side": "buy", "limit": 2650.0, "sl": 2648.0,
                                 "tp1": 2652.0, "tp": 2656.0, "reason": "Arm limit"}], "diagnostics": []}

    async def run():
        market = GoldMarket()
        terminal = database.parent / "terminal"
        market.identity["_terminal_data_path"] = str(terminal)
        trading = Trading(database, market, GoldStrategy())
        await trading.start()
        try:
            body = {"revision_id": "frozen", "symbol": "XAUUSD", "timeframe": "M15", "policy": "alert"}
            for overrides in ({"policy": "execute"}, {"timeframe": "M5"}, {"parameters": {"combined": False}}):
                with pytest.raises(TradeError, match="alert-only"):
                    await trading.deploy({**body, **overrides})
            deployment = await trading.deploy(body)
            armed = await trading.arm(deployment["id"], {})
            assert armed["armed"] and armed["mode"] == "Research" and armed["policy"] == "alert"
            candle = {"time": 220, "is_closed": True}
            for _ in range(2):
                await market.listener("XAUUSD", "M15", candle, market.identity["connection_key"])
            await asyncio.wait_for(trading._closes.join(), timeout=4)
            signal, = await trading.signals()
            assert signal["disposition"] == "ALERT" and signal["payload"]["limit"] == 2650.0
            assert signal["order_id"] is None and not market.native.sent
            path = terminal / "MQL5" / "Files" / "ChartFinanceSignals-102345.tsv"
            header, row = path.read_text(encoding="utf-8").splitlines()
            assert header.split("\t")[2:] == ["102345", "DemoServer", "0"]
            assert row.split("\t")[:9] == [signal["id"], "XAUUSD", "M15", "220", "buy", "Arm limit", "2650.0", "2648.0", "2656.0"]
            path.unlink()
            from chartfinance.trading.signal_mirror import SignalMirror
            SignalMirror(trading.ledger).publish(market.identity)
            assert path.read_text(encoding="utf-8").splitlines()[1] == row
        finally:
            await trading.stop()

    asyncio.run(run())


def test_demo_applies_both_chart_sources_once_and_stops_at_expiry(database, monkeypatch):
    async def smart_zones_entry(market, symbol, bars, parameters, instrument):
        if bars[-1]["time"] != 220:
            return []
        return [{"time": 220, "side": "buy", "sl": 1.13, "tp": 1.19, "reason": "Smart Zones LONG"}]

    monkeypatch.setattr("chartfinance.trading.smart_zones", smart_zones_entry)

    class GoldNative(Native):
        def symbol_info_tick(self, symbol):
            return Record(time_msc=int(time() * 1000), bid=1.1489, ask=1.1490)

        def order_send(self, request):
            result = super().order_send(request)
            result.order += (len(self.sent) - 1) * 10
            result.deal += (len(self.sent) - 1) * 10
            return result

    class GoldMarket(FakeMarket):
        async def symbols(self, pattern):
            return [{"symbol": "XAUUSD", "volume_min": .01, "volume_max": 100, "volume_step": .01,
                     "tick_size": .00001}]

        async def quote(self, symbol):
            quote = await super().quote(symbol)
            return {**quote, "ask": 1.1490, "bid": 1.1489}

    class ChartResearch:
        def get_revision(self, key):
            return {"id": key, "script_id": "pa-signals" if key == "indicator" else "xauusd-m15-strategy",
                    "manifest": {"kind": "indicator" if key == "indicator" else "strategy"}}

        async def evaluate_revision(self, key, bars, parameters, *, signal_time):
            assert key == "indicator" and parameters == {"strength": 3}
            if signal_time != 220:
                return {"plots": [], "visuals": []}
            return {"plots": [{"id": "long_signal", "points": [{"time": 220, "value": 1.1490}]}],
                    "visuals": [{"id": "buy_zone", "kind": "zone", "start": 160, "end": 220,
                                 "bottom": 1.148, "top": 1.150},
                                {"id": "risk", "kind": "zone", "start": 220, "end": 220, "bottom": 1.14},
                                {"id": "reward", "kind": "zone", "start": 220, "end": 220, "top": 1.18}]}

    async def run():
        monkeypatch.delenv("CF_DISABLE_BROKER_ORDERS", raising=False)
        write_workspace(database, 0, {"charts": [{"id": "gold", "symbol": "XAUUSD", "timeframe": "M15",
            "attachments": [{"id": "pa", "revision_id": "indicator", "parameters": {"strength": 3}},
                            {"id": "zones", "pine_id": "smart-zones"}]}]})
        market = GoldMarket()
        market.native = GoldNative()
        market.native.send_outcome = 10009
        trading = Trading(database, market, ChartResearch())
        await trading.start()
        try:
            body = {"revision_id": "strategy", "symbol": "XAUUSD", "timeframe": "M15",
                    "policy": "execute", "chart_id": "gold"}
            deployment = await trading.deploy(body)
            key = deployment["id"]
            authorization = {"chart_id": "gold", "account": "102345", "confirmation": "ARM DEMO"}
            with pytest.raises(TradeError, match="confirm a broker account"):
                await trading.arm(key, authorization)
            await trading.set_mode({"mode": "Demo", "account": "102345"})
            armed = await trading.arm(key, authorization)
            assert armed["chart_sources"] == ["Price Action Signals", "Smart Zones"]
            assert not await trading.signals()  # Warmup cannot execute an old marker.
            candle = {"time": 220, "is_closed": True}
            for _ in range(2):
                await market.listener("XAUUSD", "M15", candle, market.identity["connection_key"])
            await asyncio.wait_for(trading._closes.join(), timeout=4)
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            signals = {row["source"]: row for row in await trading.signals()}
            assert set(signals) == {"price-action:pa", "smart-zones:zones"}
            assert {row["order_status"] for row in signals.values()} == {"FILLED"}
            assert (signals["price-action:pa"]["revision_id"], signals["price-action:pa"]["deal_ticket"]) == ("indicator", "323")
            assert signals["smart-zones:zones"]["deal_ticket"] == "333"
            assert [(r["sl"], r["tp"], r["volume"]) for r in market.native.sent] == [(1.14, 1.18, .01), (1.13, 1.19, .01)]
            assert (await trading.deployments())[0]["last_evaluated_bar"] == 220

            trading._armed[key].deadline = time() - 1
            await market.listener("XAUUSD", "M15", {"time": 1120, "is_closed": True}, market.identity["connection_key"])
            await asyncio.wait_for(trading._closes.join(), timeout=4)
            await asyncio.wait_for(trading._orders.join(), timeout=4)
            assert len(market.native.sent) == 2
        finally:
            await trading.stop()
        restarted = Trading(database, market, ChartResearch())
        text = (await restarted.deployments())[0]
        assert not text["armed"] and "expired" in text["reason"].lower()

    asyncio.run(run())


def test_demo_automatically_resumes_and_manages_pending_limits(database):
    class LimitNative(Native):
        TRADE_ACTION_PENDING, TRADE_ACTION_MODIFY, TRADE_ACTION_REMOVE = 5, 7, 8
        ORDER_TYPE_BUY_LIMIT, ORDER_TYPE_SELL_LIMIT = 2, 3

        def orders_get(self):
            return (self.pending,) if getattr(self, "pending", None) else ()

        def order_send(self, request):
            self.sent.append(request)
            action = request["action"]
            if action == self.TRADE_ACTION_PENDING:
                assert not self.orders_get()
                self.pending = Record(ticket=320 + len(self.sent), symbol=request["symbol"], type=request["type"],
                                      state=1, volume_current=request["volume"], sl=request["sl"], tp=request["tp"],
                                      price_open=request["price"], type_time=0, magic=MAGIC, comment=request["comment"])
                retcode = 10008
            else:
                assert request["order"] == self.pending.ticket
                retcode = 10009
                if action == self.TRADE_ACTION_MODIFY:
                    self.pending.price_open, self.pending.sl, self.pending.tp = request["price"], request["sl"], request["tp"]
                else:
                    self.pending.state = 2
                    self.history_orders.append(self.pending)
            ticket = self.pending.ticket
            if action == self.TRADE_ACTION_REMOVE:
                self.pending = None
            return Record(retcode=retcode, comment="Done", order=ticket, deal=0, price=0, volume=0, request_id=9)

    class GoldMarket(FakeMarket):
        async def symbols(self, pattern):
            return [{"symbol": "XAUUSD", "volume_min": .01, "volume_max": 100, "volume_step": .01, "tick_size": .00001}]

        async def bars(self, symbol, timeframe, end=None, limit=600):
            return {"bars": [{"time": stamp, "is_closed": True} for stamp in range(100, end or 220, 60)]}

    class LimitStrategy:
        def get_revision(self, key):
            return {"id": key, "script_id": "xauusd-m15-strategy", "manifest": {"kind": "strategy"}}

        async def warmup_revision(self, key, bars, parameters):
            assert bars[-1]["time"] == 160

        async def evaluate_revision(self, key, bars, parameters, *, signal_time, portfolio):
            assert portfolio["positions"] == []
            stamp = bars[-1]["time"]
            plans = {220: ("buy", 1.14, 1.13, 1.16), 280: ("buy", 1.141, 1.13, 1.16), 340: ("sell", 1.16, 1.17, 1.14)}
            if stamp not in plans:
                return {"signals": [{"time": stamp, "side": "cancel", "reason": "Withdraw"}]}
            side, limit, sl, tp = plans[stamp]
            return {"signals": [{"time": stamp, "side": side, "reason": "Limit setup", "limit": limit, "sl": sl, "tp": tp}]}

    async def run():
        market = GoldMarket()
        market.native = LimitNative()
        trading = Trading(database, market, LimitStrategy())
        write_workspace(database, 0, {"charts": [{"id": "gold", "symbol": "XAUUSD", "timeframe": "M15",
                                                "attachments": [{"id": "zones", "pine_id": "smart-zones"}]}]})
        trading.ledger.write("INSERT INTO script VALUES ('xauusd-m15-strategy','Gold','strategy','','0')")
        trading.ledger.write("INSERT INTO script_revision VALUES ('gold','xauusd-m15-strategy',1,'','','{}','0')")
        await trading.start()
        try:
            status = await trading.set_mode({"mode": "Demo", "account": "102345"})
            assert status["mode"] == "Demo" and status["armed"]
            deployment, = await trading.deployments()
            assert deployment["expires_at"] is None
            assert deployment["chart_sources"] == ["Price Action Confluence Limit"]

            async def close(stamp):
                for _ in range(2):
                    await market.listener("XAUUSD", "M15", {"time": stamp}, market.identity["connection_key"])
                await asyncio.wait_for(trading._closes.join(), timeout=4)
                await asyncio.wait_for(trading._orders.join(), timeout=4)

            await close(220)
            assert (await trading.signals())[0]["order_status"] == "PLACED"
            assert market.native.pending.price_open == 1.14
            market.identity.update(connected=False, generation=2)
            paused = await trading.status()
            assert paused["mode"] == "Demo" and paused["demo_reconnecting"] and not paused["armed"]
            await close(280)
            assert len(market.native.sent) == 1
            market.identity.update(connected=True, generation=3)
            trading._broker_changed.set()
            async with asyncio.timeout(4):
                while not (await trading.status())["armed"]:
                    await asyncio.sleep(.01)
            assert len(market.native.sent) == 1
            await close(280)
            assert market.native.pending.price_open == 1.141
            await close(340)
            assert market.native.pending.type == market.native.ORDER_TYPE_SELL_LIMIT
            await close(400)
            assert not market.native.orders_get()
            assert [row["action"] for row in market.native.sent] == [5, 7, 8, 5, 8]

            market.identity.update(login=654321, generation=4)
            trading._broker_changed.set()
            assert (await trading.status())["mode"] == "Research"
            assert not (await trading.deployments())[0]["armed"]
        finally:
            await trading.stop()

    asyncio.run(run())


@pytest.mark.parametrize("side,label", [("buy", "long"), ("sell", "short")])
def test_same_bar_stop_cannot_generate_market_entry(side, label):
    from chartfinance.trading.chart_signals import price_action
    class Research:
        async def evaluate_revision(self, *args, **kwargs):
            return {"plots": [{"id": label + "_signal", "points": [{"time": 900, "value": 100}]}],
                    "visuals": [{"time": 900, "id": "sl_" + label, "kind": "shape"}]}
    signals = asyncio.run(price_action(Research(), {"revision_id": "test", "parameters": {}},
                                       [{"time": 900}], {"tick_size": .01}))
    assert signals == []


def test_timed_limit_and_chart_protections_at_broker_boundary():
    from chartfinance.trading.broker import account_key, prepare_order
    class Broker(Native):
        TRADE_ACTION_PENDING, ORDER_TYPE_BUY_LIMIT, ORDER_TIME_SPECIFIED = 5, 2, 2

        def symbol_info(self, symbol):
            instrument = super().symbol_info(symbol)
            instrument.expiration_mode = 15
            return instrument

    broker = Broker()
    account = account_key(broker.account.login, broker.account.server, broker.account.trade_mode)
    now = int(time())
    intent = dict(symbol="XAUUSD", side="buy", lots=.01, sl=1.13, tp=1.17)
    def prepare(**extra):
        return prepare_order(broker, account, {**intent, **extra}, comment="test", estimates=False)[0]

    request = prepare(signal_limit=1.14, signal_expiration=now+900, signal_bar=now-900)
    assert (request["action"], request["price"], request["type_time"], request["expiration"]) == (5, 1.14, 2, now+900)
    with pytest.raises(TradeError, match="too old"):
        prepare(signal_limit=1.14, signal_expiration=now+900, signal_bar=now-1801)
    with pytest.raises(TradeError, match="correct side"):
        prepare(signal_limit=1.16, signal_expiration=now+900, signal_bar=now-900)
    with pytest.raises(TradeError, match="left the confirmed"):
        prepare(chart_reference=dict(zone_low=1.13, zone_high=1.14, reference=1.135))
    with pytest.raises(TradeError, match="simulated entry"):
        prepare(chart_reference=dict(zone_low=1.13, zone_high=1.16, reference=1.135))
    assert not broker.sent


def test_demo_position_is_forwarded_and_blocks_a_second_entry(database):
    class Research:
        async def evaluate_revision(self, *args, **kwargs):
            assert kwargs["portfolio"]["positions"] == [{"side": "sell", "lots": .1, "price_open": 3110}]
            return {"signals": [dict(side="buy", limit=3000, time=900)]}

    async def run():
        trading = Trading(database, None, Research())
        arm = SimpleNamespace(binding=SimpleNamespace(account="demo"),
                              deployment=dict(symbol="XAUUSD", revision_id="v2", parameters={}))
        trading._armed["test"] = arm

        async def reconcile(*args, **kwargs):
            return {"orders": [], "positions": [dict(symbol="XAUUSD", type=1, volume=.1, price_open=3110),
                                                dict(symbol="EURUSD", type=0, volume=.1, price_open=1.1)]}

        async def unexpected(*args, **kwargs):
            pytest.fail("A second order should not be recorded")

        trading._reconcile = reconcile
        trading._record_signal = unexpected
        await trading._demo_limit_close("test", arm, [{"time": 900}], time()+20, {})

    asyncio.run(run())


@pytest.mark.parametrize("predecessor,open_limit", [
    ("upgrade_from", False), ("upgrade_from_v2", False), ("upgrade_from_v3", False),
    ("upgrade_from_v4", False), ("upgrade_from_v4", True), ("custom", False),
])
def test_demo_upgrades_preserved_strategy_without_changing_order_size(database, predecessor, open_limit):
    import json
    from chartfinance.research import Research
    from chartfinance.research.service import EXAMPLES

    async def run():
        research = Research(database, None)
        seed = json.loads((EXAMPLES / "revisions.json").read_text(encoding="utf-8"))["xauusd-m15-strategy"]
        with research.connection() as conn:
            conn.execute("INSERT INTO script VALUES ('xauusd-m15-strategy','Gold','strategy','','0')")
            conn.execute("INSERT INTO script_revision VALUES ('old','xauusd-m15-strategy',1,'',?,'{}','0')",
                         (seed["upgrade_from_v4" if predecessor == "custom" else predecessor],))
            conn.execute("""INSERT INTO strategy_deployment VALUES
                         ('original','old','XAUUSD','M15','{"combined":true}','execute',0.02,0)""")
        await research.start()
        market = FakeMarket()
        async def symbols(pattern):
            return [dict(symbol="XAUUSD", volume_min=.01, volume_step=.01, volume_max=10)]
        market.symbols = symbols
        trading = Trading(database, market, research)
        armed = []
        if predecessor == "custom":
            trading.ledger.write("UPDATE script_revision SET sha256=? WHERE id='old'", ("f" * 64,))
        if open_limit:
            trading._open_demo_limits = lambda *_: {"12"}

        async def arm(key, *args, **kwargs):
            armed.append(trading._deployment(key))
        trading.arm = arm
        await trading._start_demo_automation(SimpleNamespace(account="demo"), {"orders": []})
        latest = research.get_script("xauusd-m15-strategy")["latest_revision"]
        assert latest != "old"
        expected = "old" if open_limit or predecessor == "custom" else latest
        assert armed[0]["revision_id"] == expected
        assert armed[0]["lots"] == .02 and trading._deployment("original")["revision_id"] == "old"

    asyncio.run(run())


def test_broker_protection_exit_is_expected_only_for_a_managed_position(database, monkeypatch):
    trading = Trading(database, None, None)
    monkeypatch.setattr(trading.ledger, "query", lambda *_args: [{"order_ticket": "10", "deal_ticket": "11"}])
    empty = {"positions": {}, "orders": {}, "deals": {}}
    arm = SimpleNamespace(baseline=empty, managed_positions=set(), deployment={"symbol": "XAUUSD"})
    opened = {"order": 10, "position_id": 10, "entry": 0}
    trading._advance_baseline("demo", arm, {**empty, "positions": {"10": ()}, "deals": {"11": opened}})
    for exit_deal in ({"order": 20, "position_id": 10, "entry": 1, "reason": 0},
                      {"order": 20, "position_id": 99, "entry": 1, "reason": 5}):
        with pytest.raises(TradeError, match="External"):
            trading._advance_baseline("demo", arm, {**empty, "deals": {"11": opened, "21": exit_deal}})
    take_profit = {"order": 20, "position_id": 10, "entry": 1, "reason": 5}
    trading._advance_baseline("demo", arm, {**empty, "deals": {"11": opened, "21": take_profit}})
    assert not arm.managed_positions


def test_demo_trade_changes_use_reviewed_ticket_and_reconcile(database):
    class ChangeNative(Native):
        TRADE_ACTION_SLTP, TRADE_ACTION_MODIFY, TRADE_ACTION_REMOVE = 6, 7, 8

        def __init__(self):
            super().__init__()
            self.position = Record(ticket=701, identifier=700, symbol="EURUSD", type=0, volume=.1,
                                   price_open=1.15, profit=0, swap=0, sl=1.14, tp=1.17, time=int(time()))
            self.pending = Record(ticket=801, symbol="EURUSD", type=2, volume_current=.1, price_open=1.13, sl=0,
                                  tp=0, price_stoplimit=0, type_time=0, time_expiration=0, time_setup_msc=int(time()*1000))
            self.positions.append(self.position)
            self.pending_orders = [self.pending]

        def orders_get(self):
            return tuple(self.pending_orders)

        def order_check(self, request):
            for field in ("price", "sl", "tp", "stoplimit"):
                if field in request:
                    assert type(request[field]) is float
            return super().order_check(request)

        def order_send(self, request):
            self.sent.append(request)
            if request["action"] == self.TRADE_ACTION_SLTP:
                assert request["position"] == self.position.ticket
                self.position.sl, self.position.tp = request["sl"], request["tp"]
            elif request["action"] == self.TRADE_ACTION_MODIFY:
                assert request["order"] == self.pending.ticket
                self.pending.price_open = request["price"]
            else:
                assert request["action"] == self.TRADE_ACTION_REMOVE and request["order"] == self.pending.ticket
                self.pending_orders.clear()
                self.history_orders.append(Record(ticket=self.pending.ticket, state=2))
                # A broker may apply a change without returning the acknowledgment.
                return Record(retcode=10012, comment="Timeout", request_id=10)
            return Record(retcode=10009, comment="Done", request_id=9)

    async def run():
        market = FakeMarket()
        native = market.native = ChangeNative()
        trading = Trading(database, market, None)
        await trading.start()
        try:
            await trading.set_mode({"mode": "Demo", "account": "102345"})

            async def preview(operation, ticket, **fields):
                return await trading.preview({"operation": operation, "symbol": "EURUSD", "ticket": str(ticket), **fields})

            async def submit(approval, key):
                order = await trading.submit({"preview_id": approval["id"]}, key)
                await asyncio.wait_for(trading._orders.join(), timeout=4)
                return await trading.intent(order["id"])

            first = await preview("position_levels", 701, sl=None)
            assert first["change"]["resolved"] == {"sl": 0, "tp": 1.17}
            native.position.tp = 1.18
            stale = await submit(first, "stale-review")
            assert stale["status"] == "REJECTED" and not native.sent
            applied = await submit(await preview("position_levels", 701, sl=None, tp=1.19), "protection")
            assert applied["status"] == "APPLIED" and native.position.sl == 0 and native.position.tp == 1.19
            applied = await submit(await preview("pending_modify", 801, price=1.12), "amend")
            assert applied["status"] == "APPLIED" and native.pending.price_open == 1.12
            cancel = await preview("pending_cancel", 801)
            pending = await submit(cancel, "cancel")
            assert pending["status"] in ("UNKNOWN", "APPLIED")
            await trading.set_mode({"mode": "Demo", "account": "102345"})
            assert (await trading.intent(pending["id"]))["status"] == "APPLIED"
            assert (await trading.submit({"preview_id": cancel["id"]}, "cancel"))["id"] == pending["id"]
            assert len(native.sent) == 3 and (await trading.chart_orders())["pending"] == []
        finally:
            await trading.stop()

    asyncio.run(run())
