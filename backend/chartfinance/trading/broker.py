from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from math import isfinite
from time import time


MAGIC = 70263017
QUOTE_MAX_AGE = 15
WORKING = ("SUBMITTING", "UNKNOWN", "PLACED", "PARTIAL")


class TradeError(ValueError):
    def __init__(self, code, message, status=409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def account_key(login, server, trade_mode):
    return sha256(f"{server}\x1f{login}\x1f{trade_mode}".encode()).hexdigest()


def connection_account_key(connection):
    return account_key(connection.get("login"), connection.get("server"), connection.get("trade_mode"))


def broker_account(mt5, expected, *, require_trading=True):
    terminal = mt5.terminal_info()
    account = mt5.account_info()
    if terminal is None or account is None or not terminal.connected:
        raise TradeError("TERMINAL_DISCONNECTED", "The MetaTrader terminal is disconnected.", 503)
    if account_key(account.login, account.server, account.trade_mode) != expected:
        raise TradeError("ACCOUNT_CHANGED", "The active MT5 account changed.")
    if require_trading and not (
        terminal.trade_allowed and not terminal.tradeapi_disabled and account.trade_allowed and account.trade_expert
    ):
        raise TradeError("TRADE_DISABLED", "Enable Algo Trading and external Python trading in the approved MT5 terminal.")
    return account


def finite_number(value, name, *, positive=False):
    try:
        if isinstance(value, bool):
            raise ValueError()
        number = float(value)
        if not isfinite(number) or positive and number <= 0:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        raise TradeError("INVALID_NUMBER", f"Enter a valid {name}.", 422) from None
    return number


def aligned(value, step):
    try:
        number, interval = Decimal(str(value)), Decimal(str(step))
        return interval > 0 and number % interval == 0
    except (InvalidOperation, ValueError):
        return False


def round_to_tick(value, tick_size):
    tick = Decimal(str(tick_size))
    return float(round(Decimal(str(value)) / tick) * tick)


def validate_volume(lots, minimum, maximum, step):
    if not minimum <= lots <= maximum or not aligned(lots, step):
        raise TradeError("INVALID_VOLUME", f"Volume must be between {minimum:g} and {maximum:g} lots in steps of {step:g}.", 422)


def executable_quote(quote, side, *, now=None):
    now = time() if now is None else now
    if not quote or not -3 <= now - quote.get("time_msc", 0) / 1000 <= QUOTE_MAX_AGE:
        raise TradeError("STALE_QUOTE", "A fresh executable quote is unavailable. Check the connection and market session.", 503)
    bid, ask = quote.get("bid", 0), quote.get("ask", 0)
    if not (isfinite(bid) and isfinite(ask) and 0 < bid <= ask):
        raise TradeError("INVALID_QUOTE", "The symbol has no usable bid and ask.", 503)
    return ask if side == "buy" else bid


def validate_stops(intent, quote, tick_size, minimum_distance):
    side = intent["side"]
    reference = quote["bid"] if side == "buy" else quote["ask"]
    for field, buy_direction in (("sl", -1), ("tp", 1)):
        value = intent.get(field)
        if value is None:
            continue
        if not aligned(value, tick_size):
            raise TradeError("INVALID_STOPS", "Stop and target prices must match the symbol tick size.", 422)
        direction = buy_direction if side == "buy" else -buy_direction
        distance = direction * (Decimal(str(value)) - Decimal(str(reference)))
        if distance <= 0 or distance < Decimal(str(minimum_distance)):
            raise TradeError("INVALID_STOPS", "Check the stop and target side and the broker's minimum distance.", 422)


def record(row):
    return dict(row._asdict())


def portfolio(mt5, expected, *, require_trading=False):
    account = broker_account(mt5, expected, require_trading=require_trading)
    positions = mt5.positions_get()
    orders = mt5.orders_get()
    if positions is None or orders is None:
        raise TradeError("PORTFOLIO_UNAVAILABLE", "The terminal could not confirm positions and open orders.", 503)
    broker_account(mt5, expected, require_trading=require_trading)
    return {"positions": [record(row) for row in positions], "orders": [record(row) for row in orders]}, account


def history(mt5, expected, since, *, require_trading=False, time_offset=0):
    state, account = portfolio(mt5, expected, require_trading=require_trading)
    start = datetime.fromtimestamp(since + time_offset, UTC)
    end = datetime.fromtimestamp(time() + time_offset + 120, UTC)
    orders = mt5.history_orders_get(start, end)
    deals = mt5.history_deals_get(start, end)
    if orders is None or deals is None:
        raise TradeError("RECONCILE_UNAVAILABLE", "The terminal could not read order and deal history.", 503)
    broker_account(mt5, expected, require_trading=require_trading)
    return {**state, "history_orders": [record(row) for row in orders], "deals": [record(row) for row in deals],
            "currency": str(account.currency)}


def archived_history(mt5, expected, intent, *, time_offset=0):
    broker_account(mt5, expected, require_trading=False)
    if intent["order_ticket"]:
        selection = {"ticket": int(intent["order_ticket"])}
        orders = mt5.history_orders_get(**selection) or ()
        deals = mt5.history_deals_get(**selection) or ()
    else:
        event = (intent["submitted_at"] or intent["created_at"]) + time_offset
        interval = (datetime.fromtimestamp(event - 3600, UTC), datetime.fromtimestamp(event + 86400, UTC))
        orders = mt5.history_orders_get(*interval) or ()
        deals = mt5.history_deals_get(*interval) or ()
    broker_account(mt5, expected, require_trading=False)
    return {"history_orders": [record(row) for row in orders], "deals": [record(row) for row in deals]}


CHANGE_FIELDS = {
    "position_levels": {"sl": "sl", "tp": "tp"},
    "pending_modify": {"price": "price_open", "sl": "sl", "tp": "tp", "stop_limit": "price_stoplimit",
                       "expiration": "time_expiration"},
    "pending_cancel": {},
}


def change_target(state, change, symbol):
    position = change["operation"] == "position_levels"
    rows = state["positions" if position else "orders"]
    return next((row for row in rows if str(row["ticket"]) == change["ticket"] and row["symbol"] == symbol
                 and (position or row["type"] in range(2, 8))), None)


def change_baseline(row, operation):
    fields = (*CHANGE_FIELDS[operation].values(), "type")
    if operation == "position_levels":
        fields += ("identifier", "volume")
    else:
        fields += ("price_open", "sl", "tp", "price_stoplimit", "time_expiration", "type_time", "volume_current", "time_setup_msc")
    return {key: row.get(key) for key in fields}


def prepare_change(mt5, expected, symbol, change, *, time_offset=0):
    state, account = portfolio(mt5, expected, require_trading=True)
    operation, values = change["operation"], change["values"]
    target = change_target(state, change, symbol)
    if target is None:
        raise TradeError("TRADE_CHANGED", "The specified MT5 trade is no longer available.")
    baseline = change_baseline(target, operation)
    if "baseline" in change and change["baseline"] != baseline:
        raise TradeError("TRADE_CHANGED", "The MT5 trade changed after review. Open a fresh preview.")
    side = "buy" if target["type"] % 2 == 0 else "sell"
    quote = {"bid": None, "ask": None}
    request = {"symbol": symbol}
    resolved = {field: values.get(field, target.get(source) or 0) for field, source in CHANGE_FIELDS[operation].items()}
    if resolved and all(resolved[field] == (target.get(source) or 0) for field, source in CHANGE_FIELDS[operation].items()):
        raise TradeError("NO_TRADE_CHANGE", "The selected trade already has these values.", 422)
    if operation == "position_levels":
        request.update(action=mt5.TRADE_ACTION_SLTP, position=target["ticket"], sl=float(resolved["sl"]), tp=float(resolved["tp"]))
        if resolved["sl"] or resolved["tp"]:
            instrument = mt5.symbol_info(symbol)
            tick = mt5.symbol_info_tick(symbol)
            if instrument is None or tick is None:
                raise TradeError("STALE_QUOTE", "A quote is required to validate these protection levels.", 503)
            quote = {"time_msc": int(tick.time_msc), "bid": float(tick.bid), "ask": float(tick.ask)}
            executable_quote(quote, side, now=time() + time_offset)
            validate_stops({"side": side, **{field: value or None for field, value in resolved.items()}}, quote,
                           instrument.trade_tick_size, round(instrument.trade_stops_level * instrument.point, instrument.digits))
    elif operation == "pending_modify":
        if "stop_limit" in values and target["type"] not in (6, 7):
            raise TradeError("INVALID_TRADE_CHANGE", "Only stop-limit orders have a stop-limit price.", 422)
        if "expiration" in values and target["type_time"] not in (2, 3):
            raise TradeError("INVALID_TRADE_CHANGE", "This order does not use a specified expiration.", 422)
        request.update(action=mt5.TRADE_ACTION_MODIFY, order=target["ticket"], type_time=target["type_time"],
                       price=float(resolved["price"]), sl=float(resolved["sl"]), tp=float(resolved["tp"]),
                       stoplimit=float(resolved["stop_limit"]), expiration=resolved["expiration"])
    else:
        request.update(action=mt5.TRADE_ACTION_REMOVE, order=target["ticket"])
    check_request(mt5, request)
    lots = target["volume"] if operation == "position_levels" else target["volume_current"]
    intent = {"symbol": symbol, "side": side, "lots": lots, "quote": quote, "sl": resolved.get("sl"), "tp": resolved.get("tp"),
              "change": {**change, "baseline": baseline, "resolved": resolved}}
    return request, intent, str(account.currency)


def check_request(mt5, request):
    checked = mt5.order_check(request)
    if checked is None:
        raise TradeError("ORDER_CHECK_UNAVAILABLE", "The terminal did not complete order validation.", 503)
    if checked.retcode != 0:
        raise TradeError("ORDER_CHECK_REJECTED", f"MetaTrader order check {checked.retcode}: {checked.comment}")


def prepare_order(mt5, expected, intent, *, comment, check_risk=None, estimates=True, time_offset=0):
    state, account = portfolio(mt5, expected, require_trading=True)
    symbol, side, lots = intent["symbol"], intent["side"], intent["lots"]
    instrument = mt5.symbol_info(symbol)
    if instrument is None:
        raise TradeError("SYMBOL_UNAVAILABLE", "The requested symbol is unavailable on this account.")
    if not instrument.visible and not mt5.symbol_select(symbol, True):
        raise TradeError("SYMBOL_UNAVAILABLE", "Select the symbol in MetaTrader Market Watch.")
    if instrument.trade_mode == 0:
        raise TradeError("SYMBOL_DISABLED", "Trading is disabled for this symbol.")
    closing = intent.get("close_ticket")
    position = next((p for p in state["positions"] if str(p["ticket"]) == closing), None)
    if closing:
        expected_type = mt5.POSITION_TYPE_SELL if side == "buy" else mt5.POSITION_TYPE_BUY
        if position is None or position["symbol"] != symbol or position["type"] != expected_type or lots > position["volume"]:
            raise TradeError("POSITION_CHANGED", "The specified position or its available volume changed.")
    elif instrument.trade_mode == 3 or instrument.trade_mode == (2 if side == "buy" else 1):
        raise TradeError("SYMBOL_DIRECTION", "The symbol does not allow opening a position in that direction.")
    validate_volume(lots, instrument.volume_min, instrument.volume_max, instrument.volume_step)
    tick = mt5.symbol_info_tick(symbol)
    quote = {"time_msc": int(tick.time_msc), "bid": float(tick.bid), "ask": float(tick.ask)} if tick else None
    price = executable_quote(quote, side, now=time() + time_offset)
    reference = intent.get("chart_reference")
    if reference:
        if not reference["zone_low"] <= price <= reference["zone_high"]:
            raise TradeError("OUTSIDE_ENTRY_ZONE", "The executable quote has left the confirmed entry zone.")
        adverse = (price - reference["reference"]) * (1 if side == "buy" else -1)
        if adverse > 10 * instrument.point + 1e-12:
            raise TradeError("MISSED_ENTRY", "The quote moved beyond the simulated entry's 10-point tolerance.")
    original = intent.get("quote")
    if original:
        original_price = original["ask"] if side == "buy" else original["bid"]
        adverse_move = price - original_price if side == "buy" else original_price - price
        if adverse_move > 10 * instrument.point + 1e-12:
            raise TradeError("QUOTE_MOVED", "The executable price moved beyond the order's 10-point tolerance.")
    minimum = round(instrument.trade_stops_level * instrument.point, instrument.digits)
    limit = intent.get("signal_limit")
    if limit is not None:
        direction = 1 if side == "buy" else -1
        distance = direction * (Decimal(str(price)) - Decimal(str(limit)))
        if not aligned(limit, instrument.trade_tick_size) or distance <= 0 or distance < Decimal(str(minimum)):
            raise TradeError("INVALID_LIMIT_PRICE", "The limit must match the tick size and be on the correct side of the market.")
        validate_stops(intent, {"bid": limit, "ask": limit}, instrument.trade_tick_size, minimum)
    else:
        validate_stops(intent, quote, instrument.trade_tick_size, minimum)
    if check_risk is not None:
        check_risk(mt5, state, account, quote)

    if limit is not None:
        request = {"action": mt5.TRADE_ACTION_PENDING, "symbol": symbol, "volume": lots, "price": limit,
                   "type": mt5.ORDER_TYPE_BUY_LIMIT if side == "buy" else mt5.ORDER_TYPE_SELL_LIMIT,
                   "magic": MAGIC, "comment": comment, "type_time": mt5.ORDER_TIME_GTC,
                   "type_filling": mt5.ORDER_FILLING_RETURN, "sl": intent["sl"], "tp": intent["tp"]}
        expiration = intent.get("signal_expiration")
        if expiration is not None:
            now = time() + time_offset
            closed = intent["signal_bar"] + 900
            if not closed <= now < min(expiration, closed + 900):
                raise TradeError("EXPIRED_SIGNAL", "The signal is too old for a new pending order.")
            if quote["time_msc"] < closed * 1000:
                raise TradeError("STALE_QUOTE", "The latest quote predates the signal candle close.", 503)
            if not getattr(instrument, "expiration_mode", 0) & 4:
                raise TradeError("EXPIRATION_UNAVAILABLE", "Broker does not support timed limit orders.")
            request.update(type_time=mt5.ORDER_TIME_SPECIFIED, expiration=expiration)
        check_request(mt5, request)
        return request, quote, None, None, str(account.currency)

    order_type = mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL
    market_execution = instrument.trade_exemode == mt5.SYMBOL_TRADE_EXECUTION_MARKET
    if instrument.filling_mode & 1:
        filling = mt5.ORDER_FILLING_FOK
    elif instrument.filling_mode & 2:
        filling = mt5.ORDER_FILLING_IOC
    elif not market_execution:
        filling = mt5.ORDER_FILLING_RETURN
    else:
        raise TradeError("FILL_POLICY", "The symbol has no supported market filling policy.")

    request = {"action": mt5.TRADE_ACTION_DEAL, "symbol": symbol, "volume": lots, "type": order_type,
               "magic": MAGIC, "comment": comment, "type_time": mt5.ORDER_TIME_GTC, "type_filling": filling}
    if not market_execution:
        request.update(price=price, deviation=10)
    if closing:
        request["position"] = int(closing)
    for field in ("sl", "tp"):
        if intent.get(field) is not None:
            request[field] = intent[field]

    check_request(mt5, request)
    if not estimates:
        return request, quote, None, None, str(account.currency)
    margin = mt5.order_calc_margin(order_type, symbol, lots, price)
    estimated_cost = mt5.order_calc_profit(order_type, symbol, lots, price, quote["bid"] if side == "buy" else quote["ask"])
    return request, quote, margin, None if estimated_cost is None else -estimated_cost, str(account.currency)


def classify(retcode):
    outcome = {10008: "PLACED", 10009: "FILLED", 10010: "PARTIAL", 10007: "CANCELED"}
    known_rejections = {10004, 10006, 10013, 10014, 10015, 10016, 10017, 10018, 10019, 10020, 10021,
                        10022, 10023, 10024, 10025, 10026, 10027, 10029, 10030, 10032, 10033, 10034,
                        10035, 10036, 10038, 10039, 10040, 10041, 10042, 10043, 10044, 10045, 10046}
    return outcome.get(retcode, "REJECTED" if retcode in known_rejections else "UNKNOWN")
