import asyncio
import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Event, RLock
from time import time

from ..mt5.adapter import PERIODS, MarketError
from ..research.service import EXAMPLES, ResearchError
from ..storage import read_workspace
from .broker import (
    CHANGE_FIELDS, TradeError, archived_history, broker_account, change_baseline, classify, connection_account_key, executable_quote,
    finite_number, history, prepare_change, prepare_order, record, round_to_tick, validate_stops, validate_volume,
)
from .chart_signals import price_action, smart_zones
from .ledger import Ledger, encode, ident, order_payload, utc_now
from .signal_mirror import SignalMirror


PREVIEW_TTL = 20
MODES = {"Research", "Paper", "Demo", "Live"}
REAL_MODES = {"Demo", "Live"}
DEFAULT_RISK = {"max_lots": 1.0, "max_exposure": 2.0, "max_orders": 20, "max_loss": 100.0}
DEMO_STRATEGY = "xauusd-m15-strategy"
DEMO_LIMIT_SOURCE = "demo-limit"
DEMO_CONNECTION_ERRORS = {"TERMINAL_DISCONNECTED", "PORTFOLIO_UNAVAILABLE", "RECONCILE_UNAVAILABLE",
                          "mt5_timeout", "mt5_disconnected", "mt5_session_changed"}
PENDING_TYPES = {2: "Buy limit", 3: "Sell limit", 4: "Buy stop", 5: "Sell stop",
                 6: "Buy stop limit", 7: "Sell stop limit"}
# MT5 deals distinguish opening/reversing a position from an exit triggered by its SL or TP.
DEAL_OPEN_ENTRIES = {0, 2}
DEAL_ENTRY_OUT = 1
DEAL_PROTECTION_REASONS = {4, 5}


@dataclass(frozen=True)
class Binding:
    mode: str
    account: str
    generation: int
    connection_key: str
    alive: Event = field(default_factory=Event)


@dataclass
class Armed:
    binding: Binding
    deployment: dict
    deadline: float | None
    risk: dict
    unwatch: object
    anchor: int
    alive: Event = field(default_factory=Event)
    baseline: dict | None = None
    chart_sources: list[dict] = field(default_factory=list)
    chart_errors: dict[str, str] = field(default_factory=dict)
    managed_positions: set[str] = field(default_factory=set)
    last_evaluated_bar: int | None = None
    demo_automation: bool = False


class Trading:
    def __init__(self, db, market, research, *, mt5_utc_offset=0):
        self.ledger = Ledger(db)
        self.db = db
        self._time_offset = mt5_utc_offset
        self._signal_mirror = SignalMirror(self.ledger)
        self.market = market
        self.research = research
        self.live_enabled = os.environ.get("CF_ALLOW_LIVE") == "1"
        self._allow_real = os.environ.get("CF_DISABLE_BROKER_ORDERS") != "1"
        self._binding = None
        self._mode = "Research"
        self._epoch = 0
        self._gate = RLock()
        self._reason = "Research mode is active."
        self._previews = {}
        self._armed = {}
        self._deployment_reasons = {}
        self._demo_account = None
        self._demo_resume = None
        self._orders = asyncio.Queue(maxsize=32)
        self._closes = asyncio.Queue(maxsize=32)
        self._tasks = []
        self._listener_remove = None
        self._last_sync = None
        self._sync_account = None
        self._chart_broker_orders = {}
        self._healthy = False
        self._broker_changed = asyncio.Event()

    async def start(self):
        self.ledger.recover()
        self._listener_remove = self.market.add_closed_listener(self._on_closed)
        self._tasks = [asyncio.create_task(fn()) for fn in (self._order_loop, self._monitor, self._signal_loop)]

    def _executable_quote(self, quote, side):
        return executable_quote(quote, side, now=time() + self._time_offset)

    async def stop(self):
        self._disable("Service stopped. Restart in Research mode.")
        if self._listener_remove:
            self._listener_remove()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def _paper_key(self, connection):
        scope = connection.get("connection_key", "fixture")
        return "paper:" + scope

    def _deactivate(self, key, reason):
        arm = self._armed.get(key)
        if arm:
            arm.alive.set()
        with self._gate:
            arm = self._armed.pop(key, None)
        if arm:
            arm.unwatch()
            self._deployment_reasons[key] = reason
            if arm.demo_automation and self._mode == "Demo":
                self._reason = reason
            self.ledger.write("UPDATE order_intent SET status='CANCELED',reason=?,updated_at=? WHERE status IN ('QUEUED','VALIDATING') "
                              "AND signal_id IN (SELECT id FROM signal_event WHERE deployment_id=?)", (reason, utc_now(), key))
            self.ledger.log("deployment.disarm", key, reason=reason)

    def _disable(self, reason):
        if self._binding:
            self._binding.alive.set()
        with self._gate:
            self._epoch += 1
            self._binding = None
            self._mode = "Research"
            self._demo_account = self._demo_resume = None
            self._reason = reason
            self._previews.clear()
            for key in list(self._armed):
                self._deactivate(key, reason)
            self.ledger.write("UPDATE order_intent SET status='CANCELED',reason=?,updated_at=? "
                              "WHERE status IN ('QUEUED','VALIDATING')", (reason, utc_now()))
        while not self._orders.empty():
            self._orders.get_nowait()
            self._orders.task_done()

    def _connection_lost(self, connection):
        if self._demo_account and connection_account_key(connection) == self._demo_account:
            self._pause_demo()
        else:
            self._disable("The connection or account changed. Reconcile and select a mode again.")

    def _pause_demo(self):
        account = self._demo_account
        resume = next((arm for arm in self._armed.values() if arm.demo_automation), self._demo_resume)
        self._disable("Demo execution paused while reconnecting to MT5.")
        self._mode, self._demo_account, self._demo_resume = "Demo", account, resume

    async def _resume_demo(self, connection):
        account = self._demo_account
        if connection_account_key(connection) != account:
            self._disable("The connected account changed. Select a mode again.")
            return
        epoch = self._epoch
        try:
            state = await self._reconcile(account, require_trading=True)
        except Exception as exc:
            if epoch == self._epoch:
                self._reason = getattr(exc, "message", "Waiting for MT5 order history.")
            return
        binding = Binding("Demo", account, connection["generation"], connection["connection_key"])
        current = await self.market.connection()
        if epoch != self._epoch or not self._matches(binding, current):
            return
        if self._unresolved(account, state, allow_demo_limits=True):
            self._reason = "Waiting to reconcile outstanding MT5 orders before resuming Demo."
            return
        self._binding = binding
        try:
            await self._start_demo_automation(binding, state, previous=self._demo_resume)
        except Exception as exc:
            if self._binding is binding:
                if getattr(exc, "code", None) in DEMO_CONNECTION_ERRORS:
                    self._pause_demo()
                else:
                    self._reason = getattr(exc, "message", "Demo signal execution could not resume.")
        finally:
            if self._binding is binding:
                self._demo_resume = None

    async def status(self):
        connection = await self.market.connection()
        if self._binding and not self._matches(self._binding, connection):
            self._connection_lost(connection)
        login = str(connection["login"]) if connection.get("login") else ""
        alert = self.ledger.query("SELECT id,symbol,timeframe,side,reason,created_at FROM signal_event WHERE disposition='ALERT' "
                                  "ORDER BY created_at DESC,rowid DESC LIMIT 1")
        return {"mode": self._mode, "armed": any(arm.deployment["policy"] == "execute" for arm in self._armed.values()),
                "demo_reconnecting": self._mode == "Demo" and self._binding is None,
                "demo_automation_reason": self._reason if self._mode == "Demo" else None,
                "account_type": connection.get("account_type"),
                "account": "••••" + (login[-4:] if len(login) > 4 else "") if login else None, "queue_depth": self._orders.qsize(),
                "reason": self._reason, "last_sync": self._last_sync, "reconciliation_healthy": self._healthy,
                "real_execution_enabled": self._allow_real, "live_enabled": self.live_enabled, "last_alert": alert[0] if alert else None}

    @staticmethod
    def _matches(binding, connection):
        return (connection.get("connected") and binding.generation == connection.get("generation")
                and binding.connection_key == connection.get("connection_key")
                and (binding.mode not in REAL_MODES or binding.account == connection_account_key(connection)))

    async def set_mode(self, body):
        mode = body.get("mode")
        if not isinstance(mode, str) or mode not in MODES:
            raise TradeError("INVALID_MODE", "Choose Research, Paper, Demo or Live.", 422)
        if mode == "Research":
            return await self.disarm()
        epoch = self._epoch
        connection = await self.market.connection()
        if not connection.get("connected"):
            raise TradeError("DISCONNECTED", "Connect a market source before switching mode.", 503)
        account = self._paper_key(connection)
        if mode in REAL_MODES:
            if not self._allow_real or mode == "Live" and not self.live_enabled:
                raise TradeError("EXECUTION_DISABLED", "Broker execution is disabled in the local configuration.")
            if str(connection.get("account_type", "")).lower() != mode.lower() or not connection.get("login"):
                raise TradeError("ACCOUNT_TYPE", f"Connect a MetaTrader {mode} account first.")
            if str(body.get("account", "")).strip() != str(connection["login"]):
                raise TradeError("ACCOUNT_CONFIRMATION", "Enter the full login for the connected MT5 account.")
            if mode == "Live" and body.get("confirmation") != "ENABLE LIVE":
                raise TradeError("LIVE_CONFIRMATION", "Confirm ENABLE LIVE to allow manual live orders.")
            account = connection_account_key(connection)
            state = await self._reconcile(account, require_trading=True)
            if self._unresolved(account, state, allow_demo_limits=mode == "Demo"):
                raise TradeError("ORDERS_UNRESOLVED", "Resolve outstanding orders before enabling broker execution.")
        current = await self.market.connection()
        binding = Binding(mode, account, connection["generation"], connection["connection_key"])
        if epoch != self._epoch or not self._matches(binding, current):
            raise TradeError("CONNECTION_CHANGED", "The connection changed while enabling the mode.")
        self._disable("Starting Demo signal execution." if mode == "Demo" else
                      f"{mode} mode selected. Automated execution requires a separate arm action.")
        self._mode = mode
        self._binding = binding
        self.ledger.log("trade.mode", ident(), mode=mode)
        if mode == "Demo":
            self._demo_account = account
            try:
                await self._start_demo_automation(binding, state)
            except (TradeError, MarketError, ResearchError, ValueError) as exc:
                if self._binding is binding:
                    if getattr(exc, "code", None) in DEMO_CONNECTION_ERRORS:
                        self._pause_demo()
                    else:
                        self._reason = getattr(exc, "message", str(exc))
        return await self.status()

    async def disarm(self):
        self._disable("Emergency stop. New and queued orders are disabled.")
        self.ledger.log("trade.disarm", ident(), mode="Research")
        return await self.status()

    async def _active(self):
        binding = self._binding
        if binding is None or binding.alive.is_set():
            if self._mode == "Demo":
                raise TradeError("TERMINAL_DISCONNECTED", "Demo execution is paused until MT5 reconnects.", 503)
            raise TradeError("RESEARCH_ONLY", "Switch to Paper or confirm a broker account before placing an order.")
        connection = await self.market.connection()
        if binding is not self._binding or not self._matches(binding, connection):
            if binding is self._binding:
                self._connection_lost(connection)
            raise TradeError("CONNECTION_CHANGED", "The active execution account changed or disconnected.")
        return binding

    @staticmethod
    def _normalize(body):
        symbol, side = body.get("symbol"), body.get("side")
        if not isinstance(symbol, str) or not symbol or len(symbol) > 96 or side not in ("buy", "sell"):
            raise TradeError("INVALID_ORDER", "Select a symbol and Buy or Sell.", 422)
        ticket = body.get("position_ticket")
        ticket = str(ticket) if ticket is not None else None
        if ticket is not None and (len(ticket) > 48 or not ticket or not ticket.isalnum()):
            raise TradeError("INVALID_POSITION", "Select a valid position ticket.", 422)
        intent = {"symbol": symbol, "side": side, "lots": finite_number(body.get("lots"), "lot size", positive=True),
                  "close_ticket": ticket}
        for field in ("sl", "tp"):
            intent[field] = finite_number(body[field], field.upper(), positive=True) if body.get(field) not in (None, "") else None
        if ticket and (intent["sl"] is not None or intent["tp"] is not None):
            raise TradeError("CLOSE_STOPS", "Remove stop and target prices when closing a position.", 422)
        return intent

    async def _instrument(self, symbol):
        instrument = next((row for row in await self.market.symbols(symbol) if row["symbol"] == symbol), None)
        if instrument is None:
            raise TradeError("SYMBOL_UNAVAILABLE", "Select a symbol available from the active source.")
        return instrument

    def _check_size(self, lots, closing, risk):
        if not closing and lots > risk["max_lots"]:
            raise TradeError("RISK_VOLUME", f"Order exceeds the limit of {risk['max_lots']:g} lots.")

    async def _price_paper(self, binding, intent):
        instrument = await self._instrument(intent["symbol"])
        validate_volume(intent["lots"], instrument["volume_min"], instrument["volume_max"], instrument["volume_step"])
        quote = await self.market.quote(intent["symbol"])
        if quote.get("connection_key", binding.connection_key) != binding.connection_key:
            raise TradeError("CONNECTION_CHANGED", "The quote belongs to another source.")
        self._executable_quote(quote, intent["side"])
        validate_stops(intent, quote, instrument["tick_size"], float(instrument.get("point", 0)) * instrument.get("stops_level", 0))
        return quote, instrument

    async def preview(self, body):
        binding = await self._active()
        if "operation" in body:
            return await self._preview_change(binding, body)
        intent = self._normalize(body)
        self._check_size(intent["lots"], intent["close_ticket"], DEFAULT_RISK)
        if binding.mode == "Paper":
            quote, instrument = await self._price_paper(binding, intent)
            margin = None
            estimated_cost = (quote["ask"] - quote["bid"]) * intent["lots"] * instrument["contract_size"]
            currency = instrument.get("currency_profit")
            if intent["close_ticket"]:
                with self.ledger.db() as conn:
                    self._paper_target(conn, binding, intent)
            else:
                with self.ledger.db() as conn:
                    self._paper_risk(conn, binding, intent, DEFAULT_RISK, instrument, quote)
        else:
            if intent["close_ticket"] and not intent["close_ticket"].isdecimal():
                raise TradeError("INVALID_POSITION", "Select a valid MT5 position ticket.", 422)
            _, quote, margin, estimated_cost, currency = await self.market.mt5_call(
                lambda mt5: prepare_order(mt5, binding.account, intent, comment="CF Preview", time_offset=self._time_offset,
                    check_risk=lambda native, state, account, _: self._check_real_risk(native, binding, intent, state, account, None)),
                priority=0, timeout=10)
        key, expires_at = await self._save_preview(binding, {**intent, "quote": quote})
        return {"id": key, "mode": binding.mode, "expires_at": expires_at, "symbol": intent["symbol"],
                "side": intent["side"], "lots": intent["lots"], "quote": quote, "estimated_margin": margin,
                "estimated_cost": estimated_cost, "estimated_currency": currency, "position_ticket": intent["close_ticket"],
                "sl": intent["sl"], "tp": intent["tp"]}

    async def _preview_change(self, binding, body):
        if binding.mode not in REAL_MODES:
            raise TradeError("BROKER_MODE_REQUIRED", "Select Demo or Live to change an MT5 trade.")
        operation, symbol, ticket = body.get("operation"), body.get("symbol"), body.get("ticket")
        if (not isinstance(operation, str) or operation not in CHANGE_FIELDS or not isinstance(symbol, str)
                or not 0 < len(symbol) <= 96 or not isinstance(ticket, str) or not 0 < len(ticket) <= 20 or not ticket.isascii()
                or not ticket.isdecimal() or not 0 < int(ticket) < 2**64 or ticket != str(int(ticket))):
            raise TradeError("INVALID_TRADE_CHANGE", "Select a valid MT5 position or pending order.", 422)
        supplied = body.keys() - {"operation", "symbol", "ticket"}
        if not supplied <= CHANGE_FIELDS[operation].keys() or operation != "pending_cancel" and not supplied:
            raise TradeError("INVALID_TRADE_CHANGE", "Provide the fields to change on the selected trade.", 422)
        values = {}
        for field in supplied:
            value = body[field]
            if value is None and field in ("sl", "tp"):
                values[field] = 0
            elif field == "expiration":
                if type(value) is not int or not time() + self._time_offset < value < 4_102_444_800:
                    raise TradeError("INVALID_TRADE_CHANGE", "Enter a future expiration timestamp.", 422)
                values[field] = value
            else:
                values[field] = finite_number(value, field, positive=True)
        if self._auto_owner(binding, symbol):
            raise TradeError("DEPLOYMENT_OWNS_SYMBOL", "Disarm the strategy before changing a trade on its symbol.")
        change = {"operation": operation, "ticket": ticket, "values": values}
        _, intent, currency = await self.market.mt5_call(
            lambda mt5: prepare_change(mt5, binding.account, symbol, change, time_offset=self._time_offset),
            priority=0, timeout=10)
        key, expires_at = await self._save_preview(binding, intent)
        return {**{field: value for field, value in intent.items() if field != "change"}, "id": key,
                "mode": binding.mode, "expires_at": expires_at, "estimated_currency": currency,
                "change": {field: value for field, value in intent["change"].items() if field != "baseline"}}

    async def _save_preview(self, binding, intent):
        if binding is not await self._active():
            raise TradeError("CONNECTION_CHANGED", "The active account changed during order preview.")
        stamp, key = time(), ident()
        expires_at = stamp + PREVIEW_TTL
        self._previews = {token: entry for token, entry in self._previews.items() if entry["expires_at"] > stamp}
        if len(self._previews) >= 128:
            self._previews.pop(next(iter(self._previews)))
        self._previews[key] = {"intent": intent, "binding": binding, "expires_at": expires_at}
        return key, expires_at

    async def submit(self, body, idempotency_key):
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 128:
            raise TradeError("IDEMPOTENCY_REQUIRED", "Send a unique Idempotency-Key for this order.", 422)
        if set(body) != {"preview_id"} or not isinstance(body.get("preview_id"), str):
            raise TradeError("PREVIEW_REQUIRED", "Provide a valid order preview ID.", 422)
        key = f"manual:{idempotency_key}"
        existing = self.ledger.idempotent(key, body)
        if existing:
            return order_payload(existing)
        binding = await self._active()
        existing = self.ledger.idempotent(key, body)
        if existing:
            return order_payload(existing)
        preview_id = body["preview_id"]
        preview = self._previews.get(preview_id)
        if not preview or preview["binding"] is not binding or preview["expires_at"] <= time():
            raise TradeError("PREVIEW_EXPIRED", "Create a fresh preview and review the current quote.")
        order = self._enqueue(binding, preview["intent"], key, body, deadline=preview["expires_at"])
        del self._previews[preview_id]
        return order_payload(order)

    def _enqueue(self, binding, intent, key, body, *, deadline, signal_id=None, arm=None):
        if self._orders.full():
            raise TradeError("ORDER_QUEUE_FULL", "The order queue is full.", 503)
        with self._gate:
            self._check_gate(binding, deadline, arm)
            order = self.ledger.reserve(intent, binding.mode, binding.account, key, body, signal_id)
            self._orders.put_nowait((order["id"], binding, deadline, arm))
            return order

    @staticmethod
    def _check_gate(binding, deadline, arm=None, canceled=None):
        if binding.alive.is_set() or arm and arm.alive.is_set() or canceled and canceled.is_set():
            raise TradeError("DISARMED", "The order was stopped before submission.")
        if time() >= deadline or arm and arm.deadline is not None and time() >= arm.deadline:
            raise TradeError("AUTHORIZATION_EXPIRED", "The order or deployment authorization expired.")

    async def intent(self, key):
        intent = self.ledger.get(key)
        if intent is None:
            raise TradeError("ORDER_NOT_FOUND", "Order not found.", 404)
        return order_payload(intent)

    async def intents(self, limit=100):
        return [order_payload(row) for row in self.ledger.query("SELECT * FROM order_intent ORDER BY created_at DESC, rowid DESC LIMIT ?",
                                                                (min(max(1, int(limit)), 500),))]

    async def positions(self):
        connection = await self.market.connection()
        paper = self.ledger.query("SELECT ticket,symbol,side,lots,entry_price,sl,tp,opened_at FROM paper_position "
                                  "WHERE account_key=? ORDER BY opened_at DESC", (self._paper_key(connection),))
        if self._mode == "Paper" or not connection.get("login"):
            return await self._paper_positions(paper, connection)
        rows = self.ledger.query("SELECT payload_json FROM position_snapshot WHERE account_key=?", (connection_account_key(connection),))
        actual = [json.loads(row["payload_json"]) for row in rows]
        return [{"ticket": str(p["ticket"]), "symbol": p["symbol"], "side": "buy" if p["type"] == 0 else "sell",
                 "lots": p["volume"], "volume": p["volume"], "entry_price": p["price_open"], "sl": p["sl"], "tp": p["tp"],
                 "profit": p["profit"], "opened_at": p["time"], "mode": connection.get("account_type")} for p in actual]

    async def chart_orders(self):
        connection = await self.market.connection()
        if self._mode == "Paper" or not connection.get("login"):
            fills = self.ledger.query(
                "SELECT d.time,o.symbol,o.side,d.price,d.volume AS lots,o.close_ticket IS NOT NULL AS closing "
                "FROM paper_deal d JOIN order_intent o ON o.id=d.intent_id WHERE d.account_key=? "
                "ORDER BY d.time DESC,d.rowid DESC LIMIT 500", (self._paper_key(connection),))
            return {"pending": [], "fills": [{**fill, "closing": bool(fill["closing"])} for fill in fills]}
        if self._sync_account == connection_account_key(connection) and connection.get("connected"):
            return self._chart_broker_orders
        return {"pending": [], "fills": []}

    async def _paper_positions(self, positions, connection):
        async def mark(symbol):
            try:
                quote = await self.market.quote(symbol)
                if quote["connection_key"] == connection.get("connection_key"):
                    self._executable_quote(quote, "buy")
                    instrument = await self._instrument(symbol)
                    return quote, instrument
            except Exception:
                pass
            return None, None

        symbols = list(dict.fromkeys(p["symbol"] for p in positions))
        marks = dict(zip(symbols, await asyncio.gather(*(mark(symbol) for symbol in symbols))))
        for position in positions:
            position.update(mode="Paper", volume=position["lots"])
            quote, instrument = marks[position["symbol"]]
            if quote:
                long = position["side"] == "buy"
                close = quote["bid"] if long else quote["ask"]
                position["profit"] = (close - position["entry_price"]) * (1 if long else -1) * position["lots"] * instrument["contract_size"]
                position["profit_currency"] = instrument.get("currency_profit")
        return positions

    @staticmethod
    def _paper_target(conn, binding, intent):
        position = conn.execute("SELECT * FROM paper_position WHERE account_key=? AND ticket=?",
                                (binding.account, intent["close_ticket"])).fetchone()
        if (position is None or position["symbol"] != intent["symbol"] or position["side"] == intent["side"]
                or position["lots"] + 1e-9 < intent["lots"]):
            raise TradeError("POSITION_CHANGED", "The specified Paper position or its volume changed.")
        return position

    @staticmethod
    def _midnight():
        return utc_now() // 86400 * 86400

    def _paper_risk(self, conn, binding, intent, risk, instrument, quote):
        self._check_size(intent["lots"], intent["close_ticket"], risk)
        if intent["close_ticket"]:
            return
        positions = conn.execute("SELECT side, lots, entry_price, contract_size FROM paper_position WHERE account_key=? AND symbol=?",
                                 (binding.account, intent["symbol"])).fetchall()
        exposure = sum(p["lots"] for p in positions)
        if exposure + intent["lots"] > risk["max_exposure"] + 1e-9:
            raise TradeError("RISK_EXPOSURE", "Order would exceed the position exposure limit for this symbol.")
        today = self._midnight()
        count = conn.execute("SELECT COUNT(*) FROM paper_deal WHERE account_key=? AND time>=?",
                             (binding.account, today)).fetchone()[0]
        if count >= risk["max_orders"]:
            raise TradeError("RISK_ORDER_COUNT", "The daily Paper order limit was reached.")
        realized = conn.execute("SELECT COALESCE(SUM(d.profit),0) FROM paper_deal d JOIN order_intent i ON d.intent_id=i.id "
                                "WHERE d.account_key=? AND i.symbol=? AND d.time>=?",
                                (binding.account, intent["symbol"], today)).fetchone()[0]
        floating = sum((quote["bid"] - p["entry_price"] if p["side"] == "buy" else p["entry_price"] - quote["ask"])
                       * p["lots"] * p["contract_size"] for p in positions)
        if -(realized + min(0, floating)) >= risk["max_loss"]:
            currency = instrument.get("currency_profit", "quote currency")
            raise TradeError("RISK_LOSS", f"Daily Paper loss reached the limit in {currency}.")

    def _fill_paper(self, binding, intent, quote, instrument, risk, reason):
        price = self._executable_quote(quote, intent["side"])
        stamp, deal_ticket = utc_now(), ident()
        with self.ledger.db() as conn:
            self._paper_risk(conn, binding, intent, risk, instrument, quote)
            lots, symbol = intent["lots"], intent["symbol"]
            if intent["close_ticket"]:
                target = self._paper_target(conn, binding, intent)
                position_ticket = target["ticket"]
                direction = 1 if target["side"] == "buy" else -1
                profit = direction * (price - target["entry_price"]) * lots * target["contract_size"]
                remaining = round(target["lots"] - lots, 10)
                if remaining > 0:
                    conn.execute("UPDATE paper_position SET lots=? WHERE ticket=?", (remaining, position_ticket))
                else:
                    conn.execute("DELETE FROM paper_position WHERE ticket=?", (position_ticket,))
            else:
                profit, position_ticket = 0.0, ident()
                conn.execute("INSERT INTO paper_position(ticket,account_key,symbol,side,lots,entry_price,contract_size,sl,tp,opened_at) "
                             "VALUES(?,?,?,?,?,?,?,?,?,?)", (position_ticket, binding.account, symbol, intent["side"], lots, price,
                                                               instrument["contract_size"], intent["sl"], intent["tp"], stamp))
            conn.execute("INSERT INTO paper_deal(ticket,intent_id,account_key,position_ticket,volume,price,profit,time) VALUES(?,?,?,?,?,?,?,?)",
                         (deal_ticket, intent["id"], binding.account, position_ticket, lots, price, profit, stamp))
            changed = conn.execute("UPDATE order_intent SET status='FILLED',reason=?,quote_json=?,fill_lots=?,fill_price=?,deal_ticket=?,"
                                   "position_ticket=?,submitted_at=?,filled_at=?,updated_at=? WHERE id=? AND status='VALIDATING'",
                                   (reason, encode(quote), lots, price, deal_ticket, position_ticket, stamp, stamp, stamp, intent["id"])).rowcount
            if not changed:
                raise TradeError("DISARMED", "The Paper order was canceled before filling.")
            self.ledger.audit(conn, "order.filled", intent["id"], mode="Paper", price=price, lots=lots)

    async def _execute_paper(self, binding, intent, deadline, arm):
        if arm is None and self._auto_owner(binding, intent["symbol"]):
            raise TradeError("DEPLOYMENT_OWNS_SYMBOL", "Disarm the strategy before placing a manual order on its symbol.")
        quote, instrument = await self._price_paper(binding, intent)
        if binding is not await self._active():
            raise TradeError("CONNECTION_CHANGED", "The market source changed before the Paper fill.")
        with self._gate:
            self._check_gate(binding, deadline, arm)
            self._fill_paper(binding, intent, quote, instrument, arm.risk if arm else DEFAULT_RISK,
                             "Simulated fill at the available bid or ask.")

    def _check_real_risk(self, mt5, binding, intent, state, account, arm):
        risk = arm.risk if arm else DEFAULT_RISK
        closing, symbol = intent["close_ticket"], intent["symbol"]
        self._check_size(intent["lots"], closing, risk)
        demo_automation = arm is not None and arm.demo_automation
        if self._unresolved(binding.account, state, allow_demo_limits=demo_automation):
            raise TradeError("ORDERS_UNRESOLVED", "Reconcile outstanding broker orders before submitting again.")
        if arm and arm.baseline is not None:
            self._validate_baseline(mt5, binding, symbol, arm, state)
        if closing:
            return
        if intent.get("signal_limit") and any(row["symbol"] == symbol for row in state["positions"]):
            raise TradeError("SYMBOL_POSITIONS_EXIST", "A position opened before the limit could be submitted.")
        owned_limits = self._open_demo_limits(binding.account, state) if demo_automation and not intent.get("signal_limit") else set()
        if any(row["symbol"] == symbol and str(row["ticket"]) not in owned_limits for row in state["orders"]):
            raise TradeError("OPEN_BROKER_ORDERS", "Resolve existing broker orders for this symbol first.")
        exposure = sum(row["volume"] for row in state["positions"] if row["symbol"] == symbol)
        exposure += sum(row["volume_current"] for row in state["orders"] if row["symbol"] == symbol)
        if exposure + intent["lots"] > risk["max_exposure"] + 1e-9:
            raise TradeError("RISK_EXPOSURE", "Order would exceed the position exposure limit for this symbol.")
        today = self._midnight()
        orders = self.ledger.query("SELECT COUNT(*) AS count FROM order_attempt a JOIN order_intent i ON i.id=a.intent_id "
                                   "WHERE i.account_key=? AND a.started_at>=?", (binding.account, today))[0]["count"]
        if orders >= risk["max_orders"]:
            raise TradeError("RISK_ORDER_COUNT", "The daily broker send limit was reached.")
        since = datetime.fromtimestamp(today + self._time_offset, UTC)
        end = datetime.fromtimestamp(time() + self._time_offset + 120, UTC)
        deals = mt5.history_deals_get(since, end)
        if deals is None:
            raise TradeError("RISK_HISTORY_UNAVAILABLE", "Daily realized broker results could not be verified.", 503)
        realized = sum(row.profit + row.commission + row.swap + row.fee for row in deals if row.type in (0, 1))
        floating = sum(row["profit"] + row["swap"] for row in state["positions"])
        if -(realized + min(0, floating)) >= risk["max_loss"]:
            raise TradeError("RISK_LOSS", f"Daily loss reached the limit in {account.currency}.")

    async def _execute_real(self, binding, intent, deadline, arm):
        key, comment = intent["id"], "CF-" + intent["id"][:26]
        change = json.loads(intent["change_json"]) if intent["change_json"] else None
        canceled, sending = Event(), Event()
        if arm is None and self._auto_owner(binding, intent["symbol"]):
            raise TradeError("DEPLOYMENT_OWNS_SYMBOL", "Disarm the strategy before placing a manual order on its symbol.")

        def operation(mt5):
            self._check_gate(binding, deadline, arm, canceled)
            if change:
                request, prepared, _ = prepare_change(mt5, binding.account, intent["symbol"], change,
                                                      time_offset=self._time_offset)
                quote = prepared["quote"]
            else:
                reviewed_quote = json.loads(intent["quote_json"])
                request, quote, _, _, _ = prepare_order(
                    mt5, binding.account, {**intent, "quote": reviewed_quote}, comment=comment,
                    estimates=False, time_offset=self._time_offset,
                    check_risk=lambda native, state, account, _: self._check_real_risk(native, binding, intent, state, account, arm),
                )
            with self._gate:
                self._check_gate(binding, deadline, arm, canceled)
                self.ledger.begin_attempt(key, comment, request, quote)
            broker_account(mt5, binding.account)
            if not change or quote.get("time_msc"):
                self._executable_quote(quote, intent["side"])
            with self._gate:
                self._check_gate(binding, deadline, arm, canceled)
                sending.set()
            result = mt5.order_send(request)
            if result is None:
                error = mt5.last_error()
                return None, str(error[0]) if error else None
            payload = record(result)
            payload.pop("request", None)
            return payload, None

        try:
            result, binding_error = await self.market.mt5_call(operation, priority=0, timeout=14)
        except Exception as exc:
            with self._gate:
                canceled.set()
                if not sending.is_set() and self.ledger.get(key)["status"] == "SUBMITTING":
                    code = getattr(exc, "code", "PREFLIGHT_FAILURE")
                    status = "CANCELED" if code in {"DISARMED", "AUTHORIZATION_EXPIRED"} else "REJECTED"
                    self.ledger.result(key, status, getattr(exc, "message", "MetaTrader preflight failed before send."))
            raise
        finally:
            with self._gate:
                canceled.set()
        if not result:
            self.ledger.result(key, "UNKNOWN", "MetaTrader returned no final result. Awaiting reconciliation.", binding_error=binding_error)
            self._disable("Ambiguous MetaTrader submission. Reconcile before enabling broker execution.")
            self._broker_changed.set()
            return
        retcode = int(result["retcode"])
        status = classify(retcode)
        if intent.get("signal_limit") is not None and retcode == 10009 and result.get("order") and not result.get("deal"):
            status = "PLACED"
        if change:
            if retcode in (10009, 10025):
                status = "APPLIED"
            elif status in ("PLACED", "PARTIAL"):
                status = "UNKNOWN"
            position = change["operation"] == "position_levels"
            ticket_field = "position_ticket" if position else "order_ticket"
            self.ledger.result(key, status, f"MT5 {retcode}: {result.get('comment', '')}".rstrip(), result=result,
                               retcode=retcode, request_id=str(result["request_id"]) if result.get("request_id") else None,
                               **{ticket_field: change["ticket"]})
            self._broker_changed.set()
            if status == "UNKNOWN":
                self._disable("Ambiguous MetaTrader trade change. Reconcile before enabling broker execution.")
            return
        fill_lots = float(result.get("volume", 0)) if status in ("FILLED", "PARTIAL") else 0
        if status == "FILLED" and fill_lots < intent["lots"] - 1e-9:
            status = "PARTIAL" if fill_lots else "UNKNOWN"
        get_ticket = lambda name: str(result[name]) if result.get(name) else None
        self.ledger.result(key, status, f"MT5 {retcode}: {result.get('comment', '')}".rstrip(), result=result,
                           retcode=retcode, order_ticket=get_ticket("order"), deal_ticket=get_ticket("deal"),
                           request_id=get_ticket("request_id"), fill_lots=fill_lots,
                           fill_price=float(result["price"]) if fill_lots and result.get("price") else None,
                           filled_at=utc_now() if fill_lots else None)
        if status == "UNKNOWN":
            self._disable("Ambiguous MetaTrader submission. Reconcile before enabling broker execution.")
        self._broker_changed.set()

    async def _order_loop(self):
        while True:
            key, binding, deadline, arm = await self._orders.get()
            try:
                changed = self.ledger.write("UPDATE order_intent SET status='VALIDATING',updated_at=? WHERE id=? AND status='QUEUED'",
                                            (utc_now(), key))
                if not changed:
                    continue
                intent = self.ledger.get(key)
                if intent["signal_id"] and not intent["change_json"] and arm and (arm.demo_automation or arm.chart_sources):
                    signal, = self.ledger.query("SELECT source,payload_json FROM signal_event WHERE id=?", (intent["signal_id"],))
                    payload = json.loads(signal["payload_json"])
                    if arm.demo_automation:
                        if signal["source"] != DEMO_LIMIT_SOURCE or "limit" not in payload:
                            raise TradeError("LIMIT_REQUIRED", "Confluence accepts only verified pending limits.")
                        intent["signal_limit"] = payload["limit"]
                        intent["signal_expiration"] = payload.get("expires_at")
                        intent["signal_bar"] = payload["time"]
                    elif "reference" in payload:
                        intent["chart_reference"] = payload
                if binding is not await self._active():
                    raise TradeError("ACCOUNT_CHANGED", "The execution account changed before validation.")
                if time() >= deadline:
                    raise TradeError("PREVIEW_EXPIRED", "The quote or signal expired in the order queue.")
                if binding.mode == "Paper":
                    await self._execute_paper(binding, intent, deadline, arm)
                else:
                    await self._execute_real(binding, intent, deadline, arm)
            except Exception as exc:
                self._fail_order(key, exc, binding)
            finally:
                self._orders.task_done()

    def _fail_order(self, key, exc, binding):
        code = getattr(exc, "code", "EXECUTION_ERROR")
        reason = getattr(exc, "message", "Trade validation encountered an internal error.")
        intent = self.ledger.get(key)
        if intent and intent["status"] == "SUBMITTING":
            self.ledger.result(key, "UNKNOWN", "MetaTrader did not finish submission. Awaiting reconciliation.")
            self._disable("Ambiguous MetaTrader submission. Reconcile before enabling broker execution.")
        else:
            state = "CANCELED" if code in {"DISARMED", "AUTHORIZATION_EXPIRED", "PREVIEW_EXPIRED"} else "REJECTED"
            self.ledger.result(key, state, reason)
            if binding is self._binding and code in {"ACCOUNT_CHANGED", "CONNECTION_CHANGED", "TERMINAL_DISCONNECTED",
                                                      "TRADE_DISABLED", "EXTERNAL_ACTIVITY", "RISK_HISTORY_UNAVAILABLE",
                                                      "ORDERS_UNRESOLVED"}:
                if self._demo_account and code == "TERMINAL_DISCONNECTED":
                    self._pause_demo()
                else:
                    self._disable(reason)

    def _open_demo_limits(self, account, state):
        rows = self.ledger.query("SELECT o.order_ticket FROM order_intent o JOIN signal_event s ON o.signal_id=s.id "
                                 "WHERE o.account_key=? AND s.source=? AND o.change_json IS NULL "
                                 "AND o.status IN ('PLACED','PARTIAL')", (account, DEMO_LIMIT_SOURCE))
        tickets = {row["order_ticket"] for row in rows}
        return {str(row["ticket"]) for row in state["orders"] if row["type"] in (2, 3) and str(row["ticket"]) in tickets}

    def _unresolved(self, account, state, *, allow_demo_limits=False):
        allowed = self._open_demo_limits(account, state) if allow_demo_limits else set()
        return any(row["status"] not in {"PLACED", "PARTIAL"} or row["order_ticket"] not in allowed
                   or row["change_json"] for row in self.ledger.working(account))

    async def _reconcile(self, account, *, require_trading=False):
        pending = self.ledger.working(account)
        today = self._midnight()
        since = max(today - 6 * 86400, min([today] + [row["created_at"] - 30 for row in pending]))
        state = await self.market.mt5_call(lambda mt5: history(mt5, account, since, require_trading=require_trading,
                                                              time_offset=self._time_offset),
                                           priority=0 if require_trading else 1, timeout=12)
        merged = {**state, "history_orders": list(state["history_orders"]), "deals": list(state["deals"])}
        for row in pending:
            if row["created_at"] >= since:
                continue
            archived = await self.market.mt5_call(
                lambda mt5: archived_history(mt5, account, row, time_offset=self._time_offset), priority=8, timeout=10)
            for kind, records in archived.items():
                tickets = {item["ticket"]: item for item in merged[kind]}
                tickets.update((item["ticket"], item) for item in records)
                merged[kind] = list(tickets.values())
        await asyncio.to_thread(self.ledger.reconcile_pending, account, merged, pending)
        self._chart_broker_orders = {
            "pending": [
                {"ticket": str(row["ticket"]), "symbol": row["symbol"], "label": PENDING_TYPES[row["type"]],
                 "side": "buy" if row["type"] % 2 == 0 else "sell", "price": row["price_open"],
                 "stop_limit": row.get("price_stoplimit"), "lots": row["volume_current"], "expiration": row.get("time_expiration"),
                 "sl": row.get("sl"), "tp": row.get("tp")}
                for row in state["orders"] if row.get("type") in PENDING_TYPES
            ],
            "fills": [
                {"time": row["time_msc"] // 1000, "symbol": row["symbol"], "price": row["price"],
                 "lots": row["volume"], "side": "buy" if row["type"] == 0 else "sell",
                 "closing": row.get("entry") in (1, 3)}
                for row in sorted(merged["deals"], key=lambda deal: deal["time_msc"], reverse=True)
                if row.get("type") in (0, 1)
            ][:500],
        }
        self._last_sync, self._sync_account, self._healthy = utc_now(), account, True
        return state

    async def _monitor(self):
        while True:
            changed = self._broker_changed.is_set()
            self._broker_changed.clear()
            try:
                connection = await self.market.connection()
                if self._binding and not self._matches(self._binding, connection):
                    self._connection_lost(connection)
                if self._demo_account and self._binding is None and connection.get("connected"):
                    await self._resume_demo(connection)
                for key, arm in list(self._armed.items()):
                    if arm.deadline is not None and time() >= arm.deadline:
                        self._deactivate(key, "Deployment authorization expired.")
                    elif not self._matches(arm.binding, connection):
                        self._deactivate(key, "The strategy's connection or account changed. Warm up and arm again.")
                if connection.get("connected") and connection.get("login"):
                    self._signal_mirror.publish(connection)
                    account = connection_account_key(connection)
                    active = self._binding and self._binding.mode in REAL_MODES
                    interval = 2 if active else 10
                    if (changed or not self._last_sync or self._sync_account != account
                            or utc_now() - self._last_sync >= interval):
                        state = await self._reconcile(account, require_trading=bool(active))
                        self._monitor_deployments(account, state)
                elif connection.get("connected"):
                    self._healthy = True
                else:
                    self._healthy = False
                if connection.get("connected"):
                    await self._paper_protections(connection)
            except Exception as exc:
                self._healthy = False
                if self._binding and self._binding.mode in REAL_MODES:
                    if self._demo_account and getattr(exc, "code", None) in DEMO_CONNECTION_ERRORS:
                        self._pause_demo()
                    else:
                        self._disable(getattr(exc, "message", "Broker reconciliation failed. Check the connection and history."))
            if not self._broker_changed.is_set():
                try:
                    await asyncio.wait_for(self._broker_changed.wait(), timeout=2)
                except TimeoutError:
                    pass

    async def _paper_protections(self, connection):
        scope = self._paper_key(connection)
        positions = self.ledger.query("SELECT * FROM paper_position WHERE account_key=? AND (sl IS NOT NULL OR tp IS NOT NULL)", (scope,))
        if not positions:
            return
        binding = Binding("Paper", scope, connection["generation"], connection["connection_key"])
        for symbol in dict.fromkeys(row["symbol"] for row in positions):
            try:
                quote = await self.market.quote(symbol)
                self._executable_quote(quote, "buy")
                if quote.get("connection_key", binding.connection_key) != binding.connection_key:
                    continue
            except Exception:
                continue
            for position in (row for row in positions if row["symbol"] == symbol):
                long = position["side"] == "buy"
                price = quote["bid"] if long else quote["ask"]
                stop = position["sl"] is not None and (price <= position["sl"] if long else price >= position["sl"])
                target = position["tp"] is not None and (price >= position["tp"] if long else price <= position["tp"])
                if not (stop or target):
                    continue
                body = {"symbol": symbol, "side": "sell" if long else "buy", "lots": position["lots"],
                        "close_ticket": position["ticket"], "quote": quote}
                key = f"protect:{position['ticket']}:{quote['time_msc']}"
                if self.ledger.idempotent(key, body):
                    continue
                intent = self.ledger.reserve(body, binding.mode, binding.account, key, body)
                self.ledger.write("UPDATE order_intent SET status='VALIDATING' WHERE id=?", (intent["id"],))
                reason = "Paper stop loss triggered at the first observed executable quote." if stop else "Paper take profit triggered."
                try:
                    self._fill_paper(binding, intent, quote, {}, DEFAULT_RISK, reason)
                except TradeError as exc:
                    self._fail_order(intent["id"], exc, binding)

    @staticmethod
    def _deployment_payload(row):
        return {**{key: value for key, value in row.items() if key != "parameters_json"},
                "parameters": json.loads(row["parameters_json"])}

    @staticmethod
    def _check_deployment_policy(revision, symbol, timeframe, policy, parameters, *, chart_id=None, demo_automation=False):
        required = revision["manifest"].get("deployment")
        if revision.get("script_id") == "xauusd-m15-strategy":
            required = {"symbol": "XAUUSD", "timeframe": "M15",
                        "policy": "execute" if policy == "execute" and (chart_id or demo_automation) else "alert",
                        "parameters": {"combined": True}}
        if required and ((symbol, timeframe, policy) != (required["symbol"], required["timeframe"], required["policy"])
                         or any(key in parameters and (type(parameters[key]) is not type(value) or parameters[key] != value)
                                for key, value in required["parameters"].items())):
            raise TradeError("DEPLOYMENT_POLICY", f"This strategy is alert-only for {required['symbol']} {required['timeframe']} "
                             "with its required parameters.", 422)
        return {**parameters, **required["parameters"]} if required else parameters

    async def deploy(self, body, *, demo_automation=False):
        revision_id, symbol, timeframe = body.get("revision_id"), body.get("symbol"), body.get("timeframe")
        policy, parameters = body.get("policy", "display"), body.get("parameters", {})
        if (not isinstance(revision_id, str) or not isinstance(symbol, str)
                or not isinstance(timeframe, str) or timeframe not in PERIODS):
            raise TradeError("INVALID_DEPLOYMENT", "Choose a saved strategy revision, symbol and timeframe.", 422)
        if policy not in ("display", "alert", "execute") or not isinstance(parameters, dict) or len(encode(parameters)) > 8000:
            raise TradeError("INVALID_DEPLOYMENT", "Choose a valid policy and parameters.", 422)
        revision = self.research.get_revision(revision_id)
        if revision is None or revision["manifest"].get("kind") != "strategy":
            raise TradeError("STRATEGY_REQUIRED", "Select a saved strategy revision.", 422)
        parameters = self._check_deployment_policy(revision, symbol, timeframe, policy, parameters,
                                                   chart_id=body.get("chart_id"), demo_automation=demo_automation)
        instrument = await self._instrument(symbol)
        lots = finite_number(body.get("lots", instrument["volume_min"]), "lot size", positive=True)
        validate_volume(lots, instrument["volume_min"], instrument["volume_max"], instrument["volume_step"])
        self._check_size(lots, False, DEFAULT_RISK)
        key = ident()
        self.ledger.write("INSERT INTO strategy_deployment(id,revision_id,symbol,timeframe,parameters_json,policy,lots,created_at) "
                          "VALUES(?,?,?,?,?,?,?,?)", (key, revision_id, symbol, timeframe, encode(parameters), policy, lots, utc_now()))
        self.ledger.log("deployment.created", key, revision_id=revision_id, symbol=symbol, timeframe=timeframe, policy=policy)
        return self._deployment(key)

    def _deployment(self, key):
        rows = self.ledger.query("SELECT * FROM strategy_deployment WHERE id=?", (key,))
        if not rows:
            raise TradeError("DEPLOYMENT_NOT_FOUND", "Deployment not found.", 404)
        arm = self._armed.get(key)
        reason = self._deployment_reasons.get(key)
        if arm is None and reason is None and rows[0]["policy"] == "execute":
            transition = self.ledger.query(
                "SELECT kind,details_json FROM audit_event WHERE correlation_id=? "
                "AND kind IN ('deployment.arm','deployment.disarm') ORDER BY id DESC LIMIT 1", (key,))
            if transition:
                last = transition[0]
                details = json.loads(last["details_json"])
                if last["kind"] == "deployment.disarm":
                    reason = details.get("reason")
                elif details.get("expires_at") is not None and details["expires_at"] <= time():
                    reason = "Deployment authorization expired."
                else:
                    reason = "Service restarted. Arm the deployment again."
        return {**self._deployment_payload(rows[0]), "armed": arm is not None,
                "mode": arm.binding.mode if arm else None, "expires_at": arm.deadline if arm else None,
                "risk": arm.risk if arm else None, "reason": reason,
                "chart_sources": ([source["title"] for source in arm.chart_sources]
                                  + (["Price Action Confluence Limit"] if arm.demo_automation else [])) if arm else [],
                "chart_errors": list(arm.chart_errors.values()) if arm else [],
                "last_evaluated_bar": arm.last_evaluated_bar if arm else None}

    async def deployments(self):
        keys = self.ledger.query("SELECT id FROM strategy_deployment ORDER BY created_at DESC, rowid DESC LIMIT 100")
        return [self._deployment(row["id"]) for row in keys]

    def _auto_owner(self, binding, symbol, exclude=None):
        return any(key != exclude and arm.binding.account == binding.account and arm.deployment["symbol"] == symbol
                   and arm.deployment["policy"] == "execute" and not arm.alive.is_set()
                   for key, arm in self._armed.items())

    async def _start_demo_automation(self, binding, state, *, previous=None):
        if previous:
            deployment = previous.deployment
        else:
            rows = self.ledger.query("SELECT d.*,r.sha256 FROM strategy_deployment d JOIN script_revision r ON r.id=d.revision_id "
                                     "WHERE d.policy='execute' AND r.script_id=? ORDER BY d.rowid DESC LIMIT 1", (DEMO_STRATEGY,))
            if rows:
                deployment = rows[0]
                # Upgrade only the known bundled revision, preserving custom pins and open orders.
                seed = json.loads((EXAMPLES / "revisions.json").read_text(encoding="utf-8"))[DEMO_STRATEGY]
                predecessors = (seed.get("upgrade_from"), seed.get("upgrade_from_v2"),
                                seed.get("upgrade_from_v3"), seed.get("upgrade_from_v4"))
                if deployment["sha256"] in predecessors and not self._open_demo_limits(binding.account, state):
                    updated = self.ledger.query("SELECT id FROM script_revision WHERE script_id=? AND sha256=?",
                                                (DEMO_STRATEGY, seed["source_hash"]))
                    if updated:
                        deployment = await self.deploy({**self._deployment_payload(deployment),
                                                        "revision_id": updated[0]["id"]}, demo_automation=True)
            else:
                rows = self.ledger.query("SELECT id FROM script_revision WHERE script_id=? ORDER BY number DESC LIMIT 1", (DEMO_STRATEGY,))
                if not rows:
                    self._reason = "The saved XAUUSD M15 strategy is unavailable."
                    return
                deployment = await self.deploy({"revision_id": rows[0]["id"], "symbol": "XAUUSD", "timeframe": "M15",
                                                "policy": "execute"}, demo_automation=True)
        await self.arm(deployment["id"], {}, demo=(binding, state, previous))
        if self._binding is binding:
            self._reason = "Demo Confluence limits only. Chart signals are separate."

    async def arm(self, key, body, *, demo=None):
        deployment = self._deployment(key)
        if key in self._armed:
            raise TradeError("DEPLOYMENT_ARMED", "This deployment is already active. Disarm it before changing authorization.")
        if len(self._armed) >= 8:
            raise TradeError("DEPLOYMENT_LIMIT", "Disarm a deployment before arming another.")
        revision = self.research.get_revision(deployment["revision_id"])
        chart_id = body.get("chart_id")
        deployment["parameters"] = self._check_deployment_policy(revision, deployment["symbol"], deployment["timeframe"],
                                                                  deployment["policy"], deployment["parameters"],
                                                                  chart_id=chart_id, demo_automation=demo is not None)
        epoch = self._epoch
        connection = await self.market.connection()
        if not connection.get("connected"):
            raise TradeError("DISCONNECTED", "Connect a market source before arming a deployment.", 503)
        execute = deployment["policy"] == "execute"
        if execute:
            binding = await self._active()
        else:
            scope = connection_account_key(connection) if connection.get("login") else self._paper_key(connection)
            binding = Binding("Research", scope, connection["generation"], connection["connection_key"])
        chart_sources = []
        if execute and revision.get("script_id") == "xauusd-m15-strategy":
            if binding.mode != "Demo":
                raise TradeError("DEMO_REQUIRED", "Select Demo to execute chart entries.")
            if demo:
                if demo[0] is not binding:
                    raise TradeError("AUTHORIZATION_CHANGED", "Demo authorization changed during activation.")
            else:
                chart_sources = self._chart_sources(chart_id, deployment)
        real = execute and binding.mode in REAL_MODES
        seconds = finite_number(body.get("seconds", 900), "authorization duration", positive=True)
        if seconds > 7200:
            raise TradeError("AUTHORIZATION_DURATION", "Authorization can last up to two hours.", 422)
        risk = {metric: finite_number(body.get(metric, maximum), metric.replace("_", " "), positive=True)
                for metric, maximum in DEFAULT_RISK.items()}
        if demo:
            risk["max_lots"] = deployment["lots"]
        if any(value > DEFAULT_RISK[metric] for metric, value in risk.items()) or int(risk["max_orders"]) != risk["max_orders"]:
            raise TradeError("RISK_LIMITS", "Risk values must stay within local limits and order count must be a whole number.", 422)
        if deployment["lots"] > risk["max_lots"] and execute:
            raise TradeError("RISK_VOLUME", "The strategy's order volume exceeds its authorization.")
        symbol = deployment["symbol"]
        if execute and self._auto_owner(binding, symbol, key):
            raise TradeError("DEPLOYMENT_OWNS_SYMBOL", "An active strategy already owns this symbol and account.")
        if real:
            if not demo and (body.get("confirmation") != f"ARM {binding.mode.upper()}" or str(body.get("account", "")).strip() != str(connection["login"])):
                raise TradeError("ARM_CONFIRMATION", f"Confirm ARM {binding.mode.upper()} and the active account login.")
            state = demo[1] if demo else await self._reconcile(binding.account, require_trading=True)
            if self._unresolved(binding.account, state, allow_demo_limits=bool(demo)):
                raise TradeError("ORDERS_UNRESOLVED", "Resolve outstanding orders before arming this strategy.")
            baseline = self._baseline(symbol, state)
            previous = demo[2] if demo else None
            if previous:
                self._advance_baseline(binding.account, previous, baseline)
            else:
                owned = self._open_demo_limits(binding.account, state) if demo else set()
                if baseline["positions"] or baseline["orders"].keys() - owned:
                    raise TradeError("SYMBOL_POSITIONS_EXIST", "Close existing broker positions and resolve open orders on this symbol before arming.")
        else:
            baseline = None
            previous = None
        bars = await self._strategy_bars(deployment)
        if not bars:
            raise TradeError("WARMUP_UNAVAILABLE", "Load enough closed candles before arming this strategy.")
        if chart_sources and not demo:
            for source in chart_sources:
                await self._chart_entries(deployment, source, bars)
        else:
            await self.research.warmup_revision(deployment["revision_id"], bars, deployment["parameters"])
        unsubscribe = await self.market.watch(symbol, deployment["timeframe"])
        try:
            current = await self.market.connection()
            if (epoch != self._epoch or not self._matches(binding, current)
                    or key in self._armed or len(self._armed) >= 8 or execute and self._auto_owner(binding, symbol, key)):
                raise TradeError("AUTHORIZATION_CHANGED", "Account or execution authorization changed during warmup. Arm again.")
            deadline = None if demo else time() + seconds
            self._armed[key] = Armed(binding, deployment, deadline, risk, unsubscribe, bars[-1]["time"],
                                     baseline=baseline, chart_sources=chart_sources, demo_automation=bool(demo),
                                     managed_positions=previous.managed_positions if previous else set())
        except BaseException:
            unsubscribe()
            raise
        self._deployment_reasons[key] = None
        self.ledger.log("deployment.arm", key, mode=binding.mode, expires_at=deadline, risk=risk, revision_id=deployment["revision_id"])
        return self._deployment(key)

    def _chart_sources(self, chart_id, deployment, *, required=True):
        workspace = read_workspace(self.db)["document"] or {}
        chart = next((item for item in workspace.get("charts", ()) if item.get("id") == chart_id), None)
        if not chart or (chart.get("symbol"), chart.get("timeframe")) != (deployment["symbol"], deployment["timeframe"]):
            raise TradeError("CHART_REQUIRED", "Save a matching XAUUSD M15 chart before arming its entries.", 422)
        sources = []
        for attachment in chart.get("attachments", ()):
            attachment_id = attachment.get("id")
            parameters = attachment.get("parameters") or {}
            if not attachment_id or not isinstance(parameters, dict):
                continue
            revision_id = attachment.get("revision_id")
            revision = self.research.get_revision(revision_id) if revision_id else None
            if revision and revision.get("script_id") == "pa-signals":
                sources.append({"id": f"price-action:{attachment_id}", "title": "Price Action Signals",
                                "parameters": parameters, "revision_id": revision_id})
            elif attachment.get("pine_id") == "smart-zones" and parameters.get("showEntrySignals", True):
                sources.append({"id": f"smart-zones:{attachment_id}", "title": "Smart Zones", "parameters": parameters})
        if not sources and required:
            raise TradeError("CHART_SOURCE", "Attach Price Action Signals or enable Smart Zones entries.", 422)
        return sources

    async def _chart_entries(self, deployment, source, bars):
        instrument = await self._instrument(deployment["symbol"])
        if "revision_id" in source:
            return await price_action(self.research, source, bars, instrument)
        return await smart_zones(self.market, deployment["symbol"], bars, source["parameters"], instrument)

    async def disarm_deployment(self, key):
        self._deployment(key)
        self._deactivate(key, "Disarmed by the local user.")
        return self._deployment(key)

    async def signals(self, limit=100):
        rows = self.ledger.query("SELECT s.*,o.id AS order_id,o.status AS order_status,"
                                 "COALESCE(o.reason,(SELECT json_extract(a.details_json,'$.reason') FROM audit_event a "
                                 "WHERE a.kind='signal.blocked' AND a.correlation_id=s.id ORDER BY a.id DESC LIMIT 1)) AS order_reason,"
                                 "o.order_ticket,o.deal_ticket,o.submitted_at,o.fill_price,o.fill_lots,o.filled_at "
                                 "FROM signal_event s LEFT JOIN order_intent o ON o.id=(SELECT candidate.id FROM order_intent candidate "
                                 "WHERE candidate.signal_id=s.id ORDER BY candidate.rowid DESC LIMIT 1) "
                                 "ORDER BY s.created_at DESC,s.rowid DESC LIMIT ?",
                                 (min(max(1, int(limit)), 500),))
        return [{**{key: value for key, value in row.items() if key not in ("account_key", "payload_json")},
                 "payload": json.loads(row["payload_json"])} for row in rows]

    async def _strategy_bars(self, deployment, end=None, *, chart_only=False):
        revision = self.research.get_revision(deployment["revision_id"])
        warmup = int(revision["manifest"].get("warmup_bars", 0))
        needed = max(600, warmup + 2)
        result = await self.market.bars(deployment["symbol"], deployment["timeframe"], end=end, limit=needed)
        period = PERIODS[deployment["timeframe"]]
        now = self.market.clock() if hasattr(self.market, "clock") else time() + self._time_offset
        closed = [bar for bar in result["bars"] if bar["is_closed"] and bar["time"] + period <= now]
        # Each strategy evaluation rebuilds state from scratch. The decision
        # candle itself is not part of the required warmup.
        if end is not None and not chart_only and closed and len(closed) - 1 < warmup:
            raise TradeError("INCOMPLETE_WARMUP", f"Strategy needs {warmup} closed bars before the signal candle.")
        return closed

    async def _on_closed(self, symbol, timeframe, bar, connection_key):
        for key, arm in list(self._armed.items()):
            if (arm.binding.connection_key != connection_key or arm.deployment["symbol"] != symbol
                    or arm.deployment["timeframe"] != timeframe or bar["time"] <= arm.anchor):
                continue
            if self._closes.full():
                self._deactivate(key, "Live signal queue reached capacity. Verify load and arm again.")
                continue
            self._closes.put_nowait((key, arm, bar, time()))

    async def _signal_loop(self):
        while True:
            key, arm, bar, received = await self._closes.get()
            try:
                await self._process_close(key, arm, bar, received)
            except Exception as exc:
                if self._armed.get(key) is arm:
                    connection = await self.market.connection()
                    if arm.demo_automation and not self._matches(arm.binding, connection):
                        self._connection_lost(connection)
                    else:
                        self._deactivate(key, getattr(exc, "message", "Strategy evaluation failed. Inspect the revision and parameters."))
            finally:
                self._closes.task_done()

    async def _process_close(self, key, arm, bar, received):
        if self._armed.get(key) is not arm or bar["time"] <= arm.anchor:
            return
        binding = arm.binding
        self._check_gate(binding, received + PREVIEW_TTL, arm)
        connection = await self.market.connection()
        if not self._matches(binding, connection):
            raise TradeError("CONNECTION_CHANGED", "Execution connection changed during signal evaluation.")
        bars = await self._strategy_bars(arm.deployment, end=bar["time"] + 1, chart_only=bool(arm.chart_sources))
        if not bars or bars[-1]["time"] != bar["time"]:
            raise TradeError("CLOSED_CANDLE_UNAVAILABLE", "The closed signal candle is missing from cached history.")
        deployment = arm.deployment
        batches = []
        if arm.chart_sources:
            positions = []
            results = await asyncio.gather(
                *(self._chart_entries(deployment, source, bars) for source in arm.chart_sources),
                return_exceptions=True,
            )
            for source, result in zip(arm.chart_sources, results, strict=True):
                if isinstance(result, Exception):
                    message = getattr(result, "message", None) or "Signal calculation failed."
                    arm.chart_errors[source["id"]] = f"{source['title']}: {message}"
                elif isinstance(result, asyncio.CancelledError):
                    raise result
                else:
                    arm.chart_errors.pop(source["id"], None)
                    batches.append((source, result))
        elif not arm.demo_automation:
            positions = [row for row in await self.positions() if row["symbol"] == deployment["symbol"]]
            result = await self.research.evaluate_revision(deployment["revision_id"], bars, deployment["parameters"],
                                                           signal_time=bar["time"], portfolio={"positions": positions})
            if any(item["severity"] == "error" for item in result.get("diagnostics", ())):
                raise TradeError("STRATEGY_ERROR", "Strategy returned an error. Inspect the revision before arming again.")
            batches = [(None, result.get("signals", []))]
        if self._armed.get(key) is not arm or not self._matches(binding, await self.market.connection()):
            return
        arm.anchor = bar["time"]
        arm.last_evaluated_bar = bar["time"] - self._time_offset
        for source, signals in batches:
            for signal in signals:
                if signal["time"] == bar["time"]:
                    await self._record_signal(key, arm, signal, positions, received + PREVIEW_TTL, connection, source=source)
        if arm.demo_automation:
            try:
                await self._demo_limit_close(key, arm, bars, received + PREVIEW_TTL, connection)
                arm.chart_errors.pop(DEMO_LIMIT_SOURCE, None)
            except Exception as exc:
                arm.chart_errors[DEMO_LIMIT_SOURCE] = getattr(exc, "message", "Limit signal evaluation failed.")

    async def _demo_limit_close(self, key, arm, bars, deadline, connection):
        binding, deployment = arm.binding, arm.deployment
        current = bars[-1]["time"]
        state = await self._reconcile(binding.account, require_trading=True)
        rows = self.ledger.demo_limits(binding.account, key)
        owned = {row["order_ticket"]: row["bar_time"] for row in rows
                 if row["status"] in ("PLACED", "PARTIAL") and row["order_ticket"]}
        pending = [row for row in state["orders"] if row["symbol"] == deployment["symbol"]
                   and row["type"] in (2, 3) and str(row["ticket"]) in owned]
        if len(pending) > 1:
            raise TradeError("MULTIPLE_LIMITS", "More than one strategy limit is open. Check the MT5 orders.")
        target = pending[0] if pending else None
        fill_time = max((row["bar_time"] for row in rows if row["fill_lots"] > 0), default=None)
        positions = [{"side": "buy" if row["type"] == 0 else "sell", "lots": row["volume"],
                      "price_open": row["price_open"]} for row in state["positions"]
                     if row["symbol"] == deployment["symbol"]]
        result = await self.research.evaluate_revision(deployment["revision_id"], bars, deployment["parameters"],
                    signal_time=None if target else current,
                    portfolio={"last_limit_fill_signal_time": fill_time, "positions": positions})
        if any(item["severity"] == "error" for item in result.get("diagnostics", ())):
            raise TradeError("STRATEGY_ERROR", "Price Action Confluence could not calculate the limit setup.")
        if self._armed.get(key) is not arm:
            return
        source = {"id": DEMO_LIMIT_SOURCE}
        plans = [signal for signal in result.get("signals", ()) if signal["side"] == "cancel" or "limit" in signal]
        if positions:
            plans = [{"time": current, "side": "cancel", "reason": "Withdraw limit | position open"}]
        elif target and not plans:
            plans = [{"time": current, "side": "cancel", "reason": "Withdraw limit | no active setup"}]
        for signal in plans[-1:]:
            if not target and signal["time"] != current:
                continue
            if signal["side"] != "cancel":
                instrument = await self._instrument(deployment["symbol"])
                signal = {**signal, **{field: round_to_tick(signal[field], instrument["tick_size"]) for field in ("limit", "sl", "tp")}}
            if target and signal.get("expires_at") and signal["time"] != current:
                # Historical replay may only confirm the existing setup. Never submit
                # a plan from a missed close as a fresh replacement after reconnect.
                if (signal["time"] != owned[str(target["ticket"])]
                        or signal["expires_at"] != target.get("time_expiration")
                        or signal["side"] != ("buy" if target["type"] == 2 else "sell")
                        or (signal["limit"], signal["sl"], signal["tp"]) !=
                           (target["price_open"], target["sl"], target["tp"])):
                    signal = {"side": "cancel", "reason": "Withdraw limit | stale replacement"}
                elif signal["expires_at"] <= current + PERIODS[deployment["timeframe"]]:
                    signal = {"side": "cancel", "reason": "Withdraw limit | expired"}
            signal = {**signal, "time": current}
            change = None
            replace = False
            if target:
                replace = signal["side"] not in ("cancel", "buy" if target["type"] == 2 else "sell")
                if signal.get("expires_at") and signal["expires_at"] != target.get("time_expiration"):
                    replace = True
                cancel = replace or signal["side"] == "cancel"
                values = {} if cancel else {field: signal[key] for field, key in (("price", "limit"), ("sl", "sl"), ("tp", "tp"))
                                              if signal[key] != target["price_open" if field == "price" else field]}
                if not cancel and not values:
                    continue
                change = {"operation": "pending_cancel" if cancel else "pending_modify", "ticket": str(target["ticket"]), "values": values}
            elif signal["side"] == "cancel":
                continue
            await self._record_signal(key, arm, signal, [], deadline, connection, source=source, change=change, target=target,
                                      replace=replace)

    async def _record_signal(self, key, arm, signal, positions, deadline, connection, *, source=None, change=None,
                             target=None, replace=False):
        signal_id, deployment = ident(), arm.deployment
        source_id = source["id"] if source else "strategy"
        revision_id = (source or {}).get("revision_id", deployment["revision_id"])
        state = {"display": "DISPLAYED", "alert": "ALERT", "execute": "OBSERVED"}[deployment["policy"]]
        changed = self.ledger.write(
            "INSERT INTO signal_event(id,deployment_id,revision_id,account_key,symbol,timeframe,bar_time,side,reason,payload_json,disposition,created_at,mirror_account,source) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(deployment_id,account_key,bar_time,side,source) DO NOTHING",
            (signal_id, key, revision_id, arm.binding.account, deployment["symbol"], deployment["timeframe"],
             signal["time"], signal["side"], signal["reason"], encode(signal), state, utc_now(),
             connection_account_key(connection) if connection.get("login") else None, source_id),
        )
        if changed:
            self._signal_mirror.publish(connection, changed=True)
        if not changed or deployment["policy"] != "execute":
            return
        try:
            if (signal["side"] == "cancel" or "limit" in signal) and not arm.demo_automation:
                raise TradeError("LIMIT_ALERT_ONLY", "Pending limit instructions are available for alerts and backtests.")
            body = {"symbol": deployment["symbol"], "side": signal["side"], "lots": signal.get("volume") or deployment["lots"],
                    "sl": signal.get("sl"), "tp": signal.get("tp")}
            execution_key = f"signal:{arm.binding.account}:{key}:{revision_id}:{signal['time']}:{signal['side']}"
            if source:
                execution_key += f":{source_id}"
            if change:
                edit = {"symbol": body["symbol"], "side": "buy" if target["type"] == 2 else "sell",
                        "lots": target["volume_current"], "quote": {"bid": None, "ask": None},
                        "change": {**change, "baseline": change_baseline(target, change["operation"])}}
                order = self._enqueue(arm.binding, edit, execution_key + ":change", change, deadline=deadline,
                                      signal_id=signal_id, arm=arm)
                self.ledger.write("UPDATE signal_event SET disposition='QUEUED' WHERE id=?", (signal_id,))
                if not replace:
                    return
                await self._orders.join()
                if self.ledger.get(order["id"])["status"] != "APPLIED":
                    return
                await self._reconcile(arm.binding.account, require_trading=True)
            if signal["side"] == "close":
                if len(positions) != 1:
                    raise TradeError("NO_UNIQUE_POSITION", "Close requires one available position on the strategy symbol.")
                position = positions[0]
                body.update(position_ticket=position["ticket"], side="sell" if position["side"] == "buy" else "buy",
                            lots=position["lots"], sl=None, tp=None)
            intent = self._normalize(body)
            quote = await self.market.quote(deployment["symbol"])
            price = self._executable_quote(quote, intent["side"])
            if signal.get("expires_at") and (price <= signal["limit"] if intent["side"] == "buy" else price >= signal["limit"]):
                raise TradeError("MISSED_ENTRY", "The limit was already reached before submission.")
            if quote.get("connection_key", arm.binding.connection_key) != arm.binding.connection_key:
                raise TradeError("CONNECTION_CHANGED", "The quote belongs to another market source.")
            self._enqueue(arm.binding, {**intent, "quote": quote}, execution_key, body, deadline=deadline, signal_id=signal_id, arm=arm)
            state = "QUEUED"
        except Exception as exc:
            state = "BLOCKED"
            self.ledger.log("signal.blocked", signal_id, code=getattr(exc, "code", "SIGNAL_EXECUTION_ERROR"),
                            reason=getattr(exc, "message", "Execution policy rejected this signal."))
        self.ledger.write("UPDATE signal_event SET disposition=? WHERE id=?", (state, signal_id))

    @staticmethod
    def _baseline(symbol, state):
        positions = {str(row["identifier"]): (row["ticket"], row["type"], row["volume"], row["sl"], row["tp"])
                     for row in state["positions"] if row["symbol"] == symbol}
        orders = {str(row["ticket"]): (row["state"], row["volume_current"], row["sl"], row["tp"])
                  for row in state["orders"] if row["symbol"] == symbol}
        deals = {str(row["ticket"]): row for row in state["deals"] if row["symbol"] == symbol}
        return {"positions": positions, "orders": orders, "deals": deals}

    def _validate_baseline(self, mt5, binding, symbol, arm, state):
        since = datetime.fromtimestamp(self._midnight() + self._time_offset - 86400, UTC)
        end = datetime.fromtimestamp(time() + self._time_offset + 120, UTC)
        deals = mt5.history_deals_get(since, end)
        if deals is None:
            raise TradeError("RISK_HISTORY_UNAVAILABLE", "The strategy cannot verify external deal activity.", 503)
        with self._gate:
            today = self._midnight() + self._time_offset
            candidate = self._baseline(symbol, {**state, "deals": [record(row) for row in deals if row.time >= today]})
            self._advance_baseline(binding.account, arm, candidate)

    def _advance_baseline(self, account, arm, candidate):
        previous = arm.baseline
        if previous is None or candidate == previous:
            return
        deals = {key: row for key, row in candidate["deals"].items() if key not in previous["deals"]}
        same = self.ledger.query("SELECT order_ticket,deal_ticket FROM order_intent WHERE account_key=? AND symbol=? "
                                 "AND (order_ticket IS NOT NULL OR deal_ticket IS NOT NULL)", (account, arm.deployment["symbol"]))
        known_orders, known_deals = {row["order_ticket"] for row in same}, {row["deal_ticket"] for row in same}
        managed_positions = arm.managed_positions | {
            str(row["position_id"]) for key, row in deals.items()
            if row.get("entry") in DEAL_OPEN_ENTRIES and (key in known_deals or str(row["order"]) in known_orders)
        }
        recognized = known_deals | {
            key for key, row in deals.items()
            if str(row["order"]) in known_orders or (
                row.get("entry") == DEAL_ENTRY_OUT and row.get("reason") in DEAL_PROTECTION_REASONS
                and str(row["position_id"]) in managed_positions
            )
        }
        external = deals.keys() - recognized
        changed_positions = {key for key in previous["positions"].keys() | candidate["positions"].keys()
                             if previous["positions"].get(key) != candidate["positions"].get(key)}
        changed_orders = {key for key in previous["orders"].keys() | candidate["orders"].keys()
                          if previous["orders"].get(key) != candidate["orders"].get(key)}
        expected_positions = {str(row["position_id"]) for row in deals.values()}
        if external or changed_positions - expected_positions or changed_orders - known_orders:
            raise TradeError("EXTERNAL_ACTIVITY", "External position, order or deal activity detected. Reconcile and arm again.")
        arm.managed_positions = managed_positions & candidate["positions"].keys()
        arm.baseline = candidate

    def _monitor_deployments(self, account, state):
        for key, arm in list(self._armed.items()):
            if arm.baseline is None or arm.binding.account != account:
                continue
            try:
                with self._gate:
                    self._advance_baseline(account, arm, self._baseline(arm.deployment["symbol"], state))
            except TradeError as exc:
                self._deactivate(key, exc.message)


__all__ = ["TradeError", "Trading"]
