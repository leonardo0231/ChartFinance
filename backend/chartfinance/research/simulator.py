from ..mt5.adapter import PERIODS
from .program import finite

ENGINE_VERSION = 4


class Simulation:
    def __init__(self, settings, instrument):
        self.settings = settings
        self.instrument = instrument
        self.cash = settings["initial_cash"]
        self.point = instrument.get("point") or 0.00001
        self.contract = (instrument.get("contract_size") or 1) * settings["currency_conversion"]
        self.commission = settings["commission"]
        self.slippage = settings["slippage_points"] * self.point
        self.swap = settings["swap_per_lot_per_day"]
        self.position = None
        self.pending = []
        self.limit_order = None
        self.last_limit_fill_signal_time = None
        self.signals = []
        self.trades = []
        self.equity = []
        self.markers = []
        self.ambiguous = 0
        self.peak = self.cash
        self.max_drawdown_pct = 0
        self.max_drawdown = 0
        self.total_cost = 0
        self.last_bid = self.last_ask = None
        self.last_tick_msc = self.last_sequence = None

    def spread(self, bar):
        configured = self.settings["spread_points"]
        return (configured if configured is not None else bar.get("spread_points", 0)) * self.point

    def portfolio(self):
        position = self.position
        quantity = position["volume"] * position["direction"] if position else 0
        return {
            "cash": self.cash,
            "equity": self.mark_to_market(self.last_bid, self.last_ask),
            "position": quantity,
            "entry_price": position["entry_price"] if position else None,
            "last_limit_fill_signal_time": self.last_limit_fill_signal_time,
            "positions": [
                {"side": position["side"], "lots": position["volume"],
                 "price_open": position["entry_price"]}
            ] if position else [],
        }

    def signal(self, event, submitted_time_msc):
        if self.settings["model"] != "tick" and ("limit" in event or event["side"] == "cancel"):
            raise ValueError("Limit orders require a tick backtest")
        action = {**event, "signal_time": event["time"], "submitted_time": submitted_time_msc // 1000,
                  "submitted_time_msc": submitted_time_msc,
                  "status": "pending", "index": len(self.signals) + 1}
        if len(self.signals) >= 30_000:
            raise ValueError("The simulation exceeded its 30,000-signal output limit")
        self.signals.append(action)
        self.pending.append(action)

    def fills(self, time_msc, bid, ask, sequence=None):
        if self.limit_order and self.limit_order.get("expires_at", float("inf")) * 1000 <= time_msc:
            self.limit_order["status"] = "expired"
            self.limit_order = None
        resting = self.limit_order
        pending, self.pending = self.pending, []
        for event in pending:
            if time_msc < event["submitted_time_msc"]:
                self.pending.append(event)
                continue
            if event["side"] == "cancel" or "limit" in event:
                self._update_limit(event)
                if self.limit_order is event and "expires_at" in event:
                    # An MT5 pending order must still be resting when first submitted.
                    if time_msc >= event["expires_at"] * 1000:
                        event["status"] = "expired"
                        self.limit_order = None
                    elif (ask <= event["limit"] if event["side"] == "buy" else bid >= event["limit"]):
                        event["status"] = "missed"
                        self.limit_order = None
            else:
                self._fill_market(event, time_msc, bid, ask, sequence)
        self._fill_limit(time_msc, bid, ask, sequence, was_resting=self.limit_order is resting)

    def _update_limit(self, event):
        cancel = event["side"] == "cancel"
        if self.limit_order is not None:
            self.limit_order["status"] = "canceled" if cancel else "replaced"
            self.limit_order = None
        if cancel:
            event["status"] = "cancellation"
        elif self.position:
            event["status"] = "already_positioned"
        else:
            self.limit_order = event

    def _fill_limit(self, time_msc, bid, ask, sequence, *, was_resting):
        event = self.limit_order
        if event is None:
            return
        long = event["side"] == "buy"
        direction = 1 if long else -1
        limit = event["limit"]
        quote = ask if long else bid
        if direction * (quote - limit) > 0:
            return
        self.limit_order = None
        if self.position:
            event["status"] = "already_positioned"
            return
        price = min(limit, ask + self.slippage) if long else max(limit, bid - self.slippage)
        stop, target = event["sl"], event["tp"]
        risk = direction * (price - stop)
        tp1 = event.get("tp1")
        if "rr" in event and risk > 0:
            calculated = price + direction * risk * event["rr"]
            target = min(target, calculated) if long else max(target, calculated)
            if tp1 is not None:
                tp1 = price + direction * risk
        # Validate the original bracket. A valid resting limit can gap through its
        # stop. In the full-fill model, stop_quote then exits on this same quote.
        if (direction * (limit - stop) <= 0 or direction * (event["tp"] - limit) <= 0
                or (risk <= 0 and not was_resting) or direction * (target - price) <= 0):
            event["status"] = "invalid_price_levels"
            return
        volume = event.get("volume", self.settings["volume"])
        if not self._valid_volume(volume):
            event["status"] = "invalid_volume"
            return
        self._open(event, price, volume, stop, target, time_msc, sequence)
        self.position.update(tp1=tp1, breakeven=event["breakeven"], tp1_done=False)
        self.last_limit_fill_signal_time = event["signal_time"]
        event.update(fill_sl=stop, fill_tp=target, fill_tp1=tp1)
        self._mark_filled(event, price, time_msc, sequence)
        self.stop_quote(time_msc, bid, ask, sequence)

    def _fill_market(self, event, time_msc, bid, ask, sequence):
        side = event["side"]
        if side == "close":
            if not self.position:
                event["status"] = "no_position"
                return
            price = self._exit_at_market(event, time_msc, bid, ask, sequence)
        else:
            direction = 1 if side == "buy" else -1
            if self.position and self.position["direction"] == direction:
                event["status"] = "already_positioned"
                return
            price = ask + self.slippage if direction > 0 else bid - self.slippage
            sl = event.get("sl", self.settings["sl"])
            tp = event.get("tp", self.settings["tp"])
            if price <= 0 or (sl is not None and direction * (price - sl) <= 0) or (
                tp is not None and direction * (tp - price) <= 0
            ):
                event["status"] = "invalid_price_levels"
                return
            volume = event.get("volume", self.settings["volume"])
            if not self._valid_volume(volume):
                event["status"] = "invalid_volume"
                return
            if self.position:
                self._exit_at_market(event, time_msc, bid, ask, sequence)
            self._open(event, price, volume, sl, tp, time_msc, sequence)
        self._mark_filled(event, price, time_msc, sequence)

    def _open(self, event, price, volume, sl, tp, time_msc, sequence):
        side = event["side"]
        entry_commission = self.commission * volume
        self.cash -= entry_commission
        self.total_cost += entry_commission
        self.position = {
            "side": side, "direction": 1 if side == "buy" else -1, "volume": volume, "entry_price": price,
            "entry_time": time_msc // 1000, "entry_time_msc": time_msc,
            "entry_sequence": sequence, "signal_time": event["signal_time"],
            "submitted_time": event["submitted_time"], "submitted_time_msc": event["submitted_time_msc"],
            "sl": sl, "tp": tp, "entry_commission": entry_commission,
        }
        self.markers.append({"time": time_msc // 1000, "kind": "entry", "side": side, "price": price})

    @staticmethod
    def _mark_filled(event, price, time_msc, sequence):
        event.update(status="filled", fill_time=time_msc // 1000, fill_time_msc=time_msc,
                     fill_price=price, fill_sequence=sequence)

    def _valid_volume(self, volume):
        minimum = self.instrument.get("volume_min")
        maximum = self.instrument.get("volume_max")
        step = self.instrument.get("volume_step")
        if minimum and volume < minimum or maximum and volume > maximum:
            return False
        if step:
            units = (volume - (minimum or 0)) / step
            return abs(units - round(units)) < 1e-6
        return True

    def _exit_at_market(self, event, time_msc, bid, ask, sequence):
        if self.position["direction"] > 0:
            price = max(self.point, bid - self.slippage)
        else:
            price = ask + self.slippage
        self.close(time_msc, price, event["side"] if event["side"] == "close" else "reverse", sequence)
        return price

    def close(self, time_msc, price, reason, sequence=None):
        position = self.position
        days = time_msc // 86_400_000 - position["entry_time_msc"] // 86_400_000
        swap = days * self.swap * position["volume"]
        commission = self.commission * position["volume"]
        gross = ((price - position["entry_price"]) * position["direction"]
                 * self.contract * position["volume"])
        self.cash += gross - commission - swap
        self.total_cost += commission + swap
        self.trades.append({
            "id": len(self.trades) + 1, "side": position["side"], "volume": position["volume"],
            "signal_time": position["signal_time"], "submitted_time": position["submitted_time"],
            "submitted_time_msc": position["submitted_time_msc"],
            "entry_time": position["entry_time"], "entry_time_msc": position["entry_time_msc"],
            "entry_sequence": position["entry_sequence"], "entry_price": position["entry_price"],
            "exit_time": time_msc // 1000, "exit_time_msc": time_msc, "exit_sequence": sequence,
            "exit_price": price, "gross_pnl": gross,
            "commission": commission + position["entry_commission"],
            "swap": swap, "pnl": gross - commission - position["entry_commission"] - swap,
            "exit_reason": reason,
        })
        self.markers.append({
            "time": time_msc // 1000, "kind": "exit", "side": position["side"], "price": price,
            "reason": reason,
        })
        self.position = None

    def bar(self, bar):
        time_msc = bar["time"] * 1000
        spread = self.spread(bar)
        bid, ask = bar["open"], bar["open"] + spread
        # First resolve a stop already crossed at the open before processing new intents.
        self.stop_quote(time_msc, bid, ask)
        self.fills(time_msc, bid, ask)
        if self.position:
            position = self.position
            long = position["direction"] > 0
            low = bar["low"] if long else bar["low"] + spread
            high = bar["high"] if long else bar["high"] + spread
            sl, tp = position["sl"], position["tp"]
            hit_sl = sl is not None and (low <= sl if long else high >= sl)
            hit_tp = tp is not None and (high >= tp if long else low <= tp)
            self.ambiguous += int(hit_sl and hit_tp)
            if hit_sl:
                self.close(time_msc, max(self.point, sl - position["direction"] * self.slippage), "stop")
            elif hit_tp:
                self.close(time_msc, tp, "target")
        self.last_bid, self.last_ask = bar["close"], bar["close"] + spread

    def stop_quote(self, time_msc, bid, ask, sequence=None):
        if not self.position:
            return
        position = self.position
        direction = position["direction"]
        price = bid if direction > 0 else ask
        sl, tp = position["sl"], position["tp"]
        if sl is not None and direction * (price - sl) <= 0:
            reason = "breakeven" if position.get("tp1_done") and sl == position["entry_price"] else "stop"
            self.close(time_msc, max(self.point, price - direction * self.slippage), reason, sequence)
        elif tp is not None and direction * (price - tp) >= 0:
            self.close(time_msc, price, "target", sequence)
        elif (position.get("tp1") is not None and not position["tp1_done"]
              and direction * (price - position["tp1"]) >= 0):
            position["tp1_done"] = True
            if position["breakeven"]:
                position["sl"] = position["entry_price"]

    def tick(self, tick):
        bid, ask = tick["bid"], tick["ask"]
        if not finite(bid) or not finite(ask) or not 0 < bid <= ask:
            return False
        time_msc = tick["time_msc"]
        # With no sequence field the input order breaks millisecond ties.
        if self.last_tick_msc is not None and (
            time_msc < self.last_tick_msc or
            (time_msc == self.last_tick_msc and self.last_sequence is not None
             and "sequence" in tick and tick["sequence"] <= self.last_sequence)
        ):
            raise ValueError("Invalid tick order: expected increasing time_msc and sequence pairs")
        self.last_tick_msc, self.last_sequence = time_msc, tick.get("sequence")
        sequence = tick.get("sequence", 0)
        self.last_bid, self.last_ask = bid, ask
        self.stop_quote(time_msc, bid, ask, sequence)
        self.fills(time_msc, bid, ask, sequence)
        self._observe_equity()
        return True

    def mark_to_market(self, bid, ask):
        if not self.position or bid is None or ask is None:
            return self.cash
        position = self.position
        mark = bid if position["direction"] > 0 else ask
        return self.cash + (
            (mark - position["entry_price"]) * position["direction"] * self.contract * position["volume"]
        )

    def _observe_equity(self):
        equity = self.mark_to_market(self.last_bid, self.last_ask)
        self.peak = max(self.peak, equity)
        drawdown = self.peak - equity
        drawdown_pct = 100 * drawdown / self.peak
        self.max_drawdown = max(self.max_drawdown, drawdown)
        self.max_drawdown_pct = max(self.max_drawdown_pct, drawdown_pct)
        return equity, drawdown, drawdown_pct

    def mark(self, time):
        equity, drawdown, drawdown_pct = self._observe_equity()
        self.equity.append({"time": time, "value": equity, "drawdown": drawdown,
                            "drawdown_pct": drawdown_pct})

    def result(self):
        for event in self.pending:
            event["status"] = "unfilled_at_end"
        if self.limit_order is not None:
            self.limit_order["status"] = "unfilled_at_end"
        initial = self.settings["initial_cash"]
        end_equity = self.equity[-1]["value"]
        wins = sum(trade["pnl"] > 0 for trade in self.trades)
        gains = sum(trade["pnl"] for trade in self.trades if trade["pnl"] > 0)
        losses = -sum(trade["pnl"] for trade in self.trades if trade["pnl"] < 0)
        count = len(self.trades)
        profit_factor_state = "defined" if losses else ("no_losses" if gains else "no_gains_or_losses")
        return {
            "metrics": {
                "initial_cash": initial, "ending_equity": end_equity, "net_return": end_equity - initial,
                "return_pct": (end_equity - initial) / initial * 100,
                "realized_pnl": self.cash - initial,
                "max_drawdown": self.max_drawdown, "max_drawdown_pct": self.max_drawdown_pct,
                "trade_count": count, "win_rate": wins / count * 100 if count else None,
                "profit_factor": gains / losses if losses else None,
                "profit_factor_state": profit_factor_state, "costs": self.total_cost,
                "ambiguous_bars": self.ambiguous, "open_position": self.position is not None,
            },
            "equity": self.equity, "trades": self.trades, "signals": self.signals,
            "markers": self.markers,
        }


def backtest(program, bars, ticks, snapshot, settings, announce):
    tick_model = settings["model"] == "tick"
    if snapshot["timeframe"] not in PERIODS:
        raise ValueError("Unsupported timeframe for backtesting")
    period = PERIODS[snapshot["timeframe"]]
    sim = Simulation(settings, snapshot["instrument"])
    position = 0
    progress_step = max(1, len(bars) // 20)
    for index, bar in enumerate(bars):
        if index % progress_step == 0:
            announce(index * 100 // len(bars))
        start, end = bar["time"], bar["time"] + period
        if not bar.get("is_closed", True):
            continue
        if start < snapshot["from"]:
            if end <= snapshot["from"]:
                if tick_model:
                    while position < len(ticks) and ticks[position]["time_msc"] < end * 1000:
                        program.tick(ticks[position], sim.portfolio(), capture=False)
                        position += 1
                program.bar(bar, sim.portfolio(), capture=False)
            continue
        if end > snapshot["to"]:
            break
        if tick_model:
            # Ticks before a bar's close may access only previously closed bars.
            while position < len(ticks) and ticks[position]["time_msc"] < end * 1000:
                tick = ticks[position]
                position += 1
                if tick["time_msc"] >= snapshot["from"] * 1000 and sim.tick(tick):
                    for event in program.tick(tick, sim.portfolio()):
                        sim.signal(event, tick["time_msc"])
        else:
            sim.bar(bar)
        for event in program.bar(bar, sim.portfolio()):
            sim.signal(event, end * 1000)
        sim.mark(start)
    if not sim.equity:
        raise ValueError("The requested snapshot range has no complete bars")
    return sim.result()
