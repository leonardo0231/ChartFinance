import asyncio
from concurrent.futures import Future
from datetime import datetime, timezone
from importlib import import_module
from itertools import count
from queue import Empty, Full, PriorityQueue
from threading import Thread
from time import monotonic


PERIODS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}


class MarketError(Exception):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class NativeWorker:
    """All calls into the MT5 extension run on one thread, in priority order."""

    def __init__(self, module=None):
        self.module = module
        self.queue = PriorityQueue(maxsize=128)
        self.sequence = count()
        self.thread = Thread(target=self._work, daemon=True, name="chartfinance-mt5")
        self.closed = False

    def start(self):
        self.thread.start()

    def submit(self, operation, priority=10):
        if self.closed:
            raise MarketError("mt5_unavailable", "The terminal worker is shutting down.")
        future = Future()
        try:
            self.queue.put_nowait((priority, next(self.sequence), operation, future))
        except Full as error:
            raise MarketError("mt5_busy", "The terminal request queue is full.") from error
        return future

    def _work(self):
        while True:
            _, _, operation, future = self.queue.get()
            if operation is None:
                if self.module is not None:
                    self.module.shutdown()
                return
            if not future.set_running_or_notify_cancel():
                continue
            try:
                if self.module is None:
                    self.module = import_module("MetaTrader5")
                future.set_result(operation(self.module))
            except ImportError as error:
                future.set_exception(MarketError("mt5_unavailable", f"MetaTrader5 Python binding unavailable: {error}"))
            except Exception as error:
                future.set_exception(error)

    async def stop(self):
        self.closed = True
        while True:
            try:
                _, _, _, pending = self.queue.get_nowait()
            except Empty:
                break
            pending.cancel()
        self.queue.put_nowait((-1, next(self.sequence), None, None))
        await asyncio.to_thread(self.thread.join, 2)


def identity(mt5):
    terminal = mt5.terminal_info()
    account = mt5.account_info() if terminal and terminal.connected else None
    if account is None:
        return {"connected": False, "build": getattr(terminal, "build", None)}
    mode = account.trade_mode
    account_type = {0: "Demo", 1: "Contest", 2: "Live"}.get(mode, "Unknown")
    return {
        "connected": True,
        "login": int(account.login),
        "server": account.server,
        "currency": account.currency,
        "currency_digits": getattr(account, "currency_digits", 2),
        "trade_mode": mode,
        "account_type": account_type,
        "connection_key": f"mt5:{account_type.lower()}:{account.server}",
        "trade_allowed": bool(terminal.trade_allowed and account.trade_allowed),
        "trade_expert": bool(account.trade_expert),
        "tradeapi_disabled": bool(terminal.tradeapi_disabled),
        "margin_mode": getattr(account, "margin_mode", None),
        "build": terminal.build,
        "max_bars": getattr(terminal, "maxbars", None),
        "_terminal_data_path": getattr(terminal, "data_path", None),
    }


def guarded_read(mt5, expected, operation):
    def current_session():
        account = mt5.account_info()
        return (int(account.login), account.server, account.trade_mode) if account is not None else None

    if current_session() != expected:
        raise MarketError("mt5_session_changed", "The terminal account changed before the market read.")
    result = operation(mt5)
    if current_session() != expected:
        raise MarketError("mt5_session_changed", "The terminal account changed during the market read.")
    return result


class RealAdapter:
    def __init__(self, terminal):
        self.terminal = str(terminal) if terminal else None
        self.next_initialize = 0

    def health(self, mt5):
        details = identity(mt5)
        if details["connected"] or monotonic() < self.next_initialize:
            return details
        mt5.shutdown()
        self.next_initialize = monotonic() + 8
        args = (self.terminal,) if self.terminal else ()
        if not mt5.initialize(*args, timeout=2500):
            return {**details, "binding_error": _last_error(mt5)}
        return identity(mt5)


def _last_error(mt5):
    code, message = mt5.last_error()
    return {"code": int(code), "message": str(message)}


def read_symbols(mt5):
    rows = mt5.symbols_get()
    if rows is None:
        raise MarketError("symbol_read_failed", "The terminal could not return instruments.", _last_error(mt5))
    return [{
        "symbol": row.name,
        "description": row.description,
        "group": row.path.split("\\")[0],
        "digits": int(row.digits),
        "point": float(row.point),
        "tick_size": float(row.trade_tick_size),
        "contract_size": float(row.trade_contract_size),
        "volume_min": float(row.volume_min),
        "volume_max": float(row.volume_max),
        "volume_step": float(row.volume_step),
        "currency_base": row.currency_base,
        "currency_profit": row.currency_profit,
        "currency_margin": row.currency_margin,
        "chart_mode": getattr(row, "chart_mode", None),
        "execution_mode": int(row.trade_exemode),
        "filling_mode": int(row.filling_mode),
        "trade_mode": int(row.trade_mode),
        "stops_level": int(row.trade_stops_level),
        "freeze_level": int(row.trade_freeze_level),
        "visible": bool(row.visible),
    } for row in rows]


def _select(mt5, symbol):
    info = mt5.symbol_info(symbol)
    if info is None:
        raise MarketError("unknown_symbol", "The exact broker symbol was not found.", _last_error(mt5))
    if not info.select and not mt5.symbol_select(symbol, True):
        raise MarketError("symbol_unavailable", "The terminal could not select this instrument.", _last_error(mt5))


def _bar_rows(mt5, rows):
    if rows is None:
        code = _last_error(mt5)
        if code["code"] == -4:  # RES_E_NOT_FOUND (including unavailable history).
            return []
        raise MarketError("history_unavailable", "The terminal could not return bar history.", code)
    by_time = {}
    for row in rows:
        stamp = int(row["time"])
        by_time[stamp] = {
            "time": stamp,
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "tick_volume": int(row["tick_volume"]),
            "real_volume": int(row["real_volume"]),
            "spread_points": int(row["spread"]),
            "is_closed": True,
        }
    return [by_time[stamp] for stamp in sorted(by_time)]


def latest_bars(mt5, symbol, timeframe, limit, capture_quote=False):
    _select(mt5, symbol)
    period = getattr(mt5, f"TIMEFRAME_{timeframe}")
    bars = _bar_rows(mt5, mt5.copy_rates_from_pos(symbol, period, 0, limit))
    if bars:
        bars[-1]["is_closed"] = False
    quote = mt5.symbol_info_tick(symbol) if capture_quote else None
    return bars, int(quote.time_msc) if quote else None


def bars_before(mt5, symbol, timeframe, end, limit):
    """Read a bounded tail of native bars without opening another terminal session."""
    if mt5.symbol_info(symbol) is None:
        raise MarketError("unknown_symbol", "The exact broker symbol was not found.", _last_error(mt5))
    period = getattr(mt5, f"TIMEFRAME_{timeframe}")
    return _bar_rows(mt5, mt5.copy_rates_from(symbol, period, utc(end - 1), limit))


def range_bars(mt5, symbol, timeframe, start, end):
    _select(mt5, symbol)
    period = getattr(mt5, f"TIMEFRAME_{timeframe}")
    latest = mt5.copy_rates_from_pos(symbol, period, 0, 1)
    open_time = int(latest[-1]["time"]) if latest is not None and len(latest) else None
    rows = mt5.copy_rates_range(symbol, period, utc(start), utc(end - 1))
    bars = [bar for bar in _bar_rows(mt5, rows) if start <= bar["time"] < end]
    if bars:
        newest = open_time if open_time is not None else bars[-1]["time"]
        for bar in bars:
            bar["is_closed"] = bar["time"] < newest
    return bars


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def read_quote(mt5, symbol):
    _select(mt5, symbol)
    quote = mt5.symbol_info_tick(symbol)
    if quote is None:
        raise MarketError("quote_unavailable", "The terminal could not return a quote.", _last_error(mt5))
    return {field: getattr(quote, field) for field in ("time_msc", "bid", "ask", "last", "volume", "volume_real", "flags")}


def range_ticks(mt5, symbol, start_msc, end_msc):
    _select(mt5, symbol)
    # Widen argument boundaries to whole seconds to accommodate bindings that
    # truncate datetimes. Apply the true half-open boundaries at millisecond precision.
    start, end = start_msc // 1000, (end_msc + 999) // 1000
    rows = mt5.copy_ticks_range(symbol, utc(start), utc(end), mt5.COPY_TICKS_ALL)
    if rows is None:
        raise MarketError("ticks_unavailable", "The terminal could not return ticks.", _last_error(mt5))
    return [{
        "time_msc": int(row["time_msc"]),
        "bid": float(row["bid"]),
        "ask": float(row["ask"]),
        "last": float(row["last"]),
        "volume": int(row["volume"]),
        "volume_real": float(row["volume_real"]),
        "flags": int(row["flags"]),
        "source": "mt5",
    } for row in rows if start_msc <= row["time_msc"] < end_msc]
