"""Closed-bar EUR/USD and XAU/USD research overlay for ChartFinance MT5."""

from collections import Counter, deque
from dataclasses import dataclass
from decimal import Decimal
from math import ceil
from typing import NamedTuple


META = indicator(
    title="Markov Trend Channel",
    warmup_bars=1505,
    inputs=("bars", "market"),
    parameters={
        "pivot_strength": Int(2, min=1, max=6),
        "equal_ticks": Int(1, min=0, max=100),
        "markov_window": Int(120, min=8, max=500),
        "markov_min_row": Int(20, min=1, max=500),
        "markov_threshold": Float(0.55, min=0.5, max=1.0),
        "markov_filter": {**Bool(True), "title": "Apply Markov filter"},
        "slope_tolerance": Float(0.35, min=0, max=1),
        "width_tolerance": Float(0.25, min=0, max=1),
        "zone_fraction": Float(0.25, min=0.05, max=0.5),
        "pattern": {**Choice("double", ("double", "flag", "triangle", "rectangle", "head_shoulders")),
                    "title": "Pattern"},
        "entry": {**Choice("breakout", ("zone", "confirmation", "breakout", "retest")), "title": "Entry method"},
        "confirmation": {**Choice("prior_bar", ("prior_bar", "swing", "pattern_level", "engulfing", "pin_bar")),
                         "title": "Confirmation candle"},
        "microchannel": {**Choice("observe", ("observe", "require")), "title": "Microchannel"},
        "setup_bars": Int(24, min=5, max=72),
        "break_ticks": Int(1, min=0, max=100),
        "stop": {**Choice("formation", ("formation", "last_pivot")), "title": "Stop placement"},
        "stop_ticks": Int(2, min=0, max=100),
        "target": {**Choice("risk", ("risk", "swing", "channel", "consolidation", "measured")), "title": "Target"},
        "reward_risk": Float(1.5, min=0.1, max=10),
        "order": {**Choice("market", ("market", "stop", "limit", "stop_limit")), "title": "Order type"},
        "management": {**Choice("fixed", ("fixed", "partial", "trail", "partial_trail")), "title": "Trade management"},
        "risk_cash": Float(100, min=0.01, max=1_000_000),
        "commission": Float(0, min=0, max=1000),
        "slippage_ticks": Int(0, min=0, max=100),
    },
    outputs=("channel_upper", "channel_lower", "p_bullish", "baseline_bullish",
             "trigger", "stop", "target", "research_records"),
)

M5, M15, H1 = 300, 900, 3600
PRICE_EPSILON = 1e-12
LONG, SHORT, NEUTRAL = "#4bc9ae", "#eb788a", "#a9a4c1"
STRUCTURE = {1: "bullish", -1: "bearish", 0: "unclear"}


class Candle(NamedTuple):
    time: int
    open: float
    high: float
    low: float
    close: float


class Pivot(NamedTuple):
    side: int
    time: int
    price: float


class PriceLine(NamedTuple):
    anchor: Pivot
    slope: float

    def at(self, time):
        return self.anchor.price + (time - self.anchor.time) * self.slope


def line(first, second):
    return PriceLine(second, (second.price - first.price) / (second.time - first.time))


def horizontal(time, price):
    return PriceLine(Pivot(0, time, price), 0)


def direction(bar):
    return (bar.close > bar.open) - (bar.close < bar.open)


def extreme(bar, side):
    return bar.high if side > 0 else bar.low


def comparison(value, tolerance):
    tolerance += PRICE_EPSILON
    return (value > tolerance) - (value < -tolerance)


class ClosedCandles:
    def __init__(self, period):
        self.period = period
        self.rows = []

    def update(self, bar):
        start = bar.time - bar.time % self.period
        if bar.time == start:
            self.rows = [bar]
        elif self.rows and self.rows[0].time == start and bar.time == start + len(self.rows) * M5:
            self.rows.append(bar)
        else:
            self.rows = []
        if len(self.rows) == self.period // M5:
            rows, self.rows = self.rows, []
            return Candle(start, rows[0].open, max(row.high for row in rows),
                          min(row.low for row in rows), rows[-1].close)
        return None


class Swings:
    def __init__(self, strength):
        self.strength = strength
        self.window = deque(maxlen=2 * strength + 1)
        self.pivots = {1: deque(maxlen=2), -1: deque(maxlen=2)}

    def update(self, bar):
        self.window.append(bar)
        if len(self.window) < self.window.maxlen:
            return []
        center = self.window[self.strength]
        result = []
        for side in (1, -1):
            price = extreme(center, side)
            if all(other is center or side * (price - extreme(other, side)) > 0
                   for other in self.window):
                pivot = Pivot(side, center.time, price)
                self.pivots[side].append(pivot)
                result.append(pivot)
        return result

    def trend(self, tolerance):
        highs, lows = self.pivots[1], self.pivots[-1]
        if len(highs) < 2 or len(lows) < 2:
            return 0
        high_dir = comparison(highs[-1].price - highs[0].price, tolerance)
        low_dir = comparison(lows[-1].price - lows[0].price, tolerance)
        return high_dir if high_dir == low_dir else 0


class Markov:
    def __init__(self, window, min_row):
        self.window = window
        self.min_row = min_row
        self.pairs = deque()
        self.transitions = Counter()
        self.unconditional = Counter()
        self.previous = None
        self.probability = self.baseline = None
        self.scored = 0
        self.markov_loss = self.baseline_loss = 0.0

    def update(self, bar, scoring=True):
        current = direction(bar)
        adjacent = self.previous is not None and bar.time - self.previous.time == M15
        if scoring and adjacent and current and self.probability is not None and self.baseline is not None:
            observed = int(current > 0)
            self.markov_loss += (self.probability - observed) ** 2
            self.baseline_loss += (self.baseline - observed) ** 2
            self.scored += 1
        if self.previous is not None:
            # The rolling window contains slots, including those with a doji or time gap.
            pair = (direction(self.previous) if adjacent else 0, current)
            self.pairs.append(pair)
            self._count(pair, 1)
            if len(self.pairs) > self.window:
                self._count(self.pairs.popleft(), -1)
        self.previous = bar
        bulls = self.transitions[current, 1]
        row = bulls + self.transitions[current, -1]
        total = self.unconditional[1] + self.unconditional[-1]
        full = len(self.pairs) == self.window
        self.probability = bulls / row if full and current and row >= self.min_row else None
        self.baseline = self.unconditional[1] / total if full and total else None
        return {
            "m15_close_time": bar.time + M15, "direction": current, "window_slots": len(self.pairs),
            "bull_bull": self.transitions[1, 1], "bull_bear": self.transitions[1, -1],
            "bear_bull": self.transitions[-1, 1], "bear_bear": self.transitions[-1, -1],
            "dojis": self.unconditional[0], "p_bullish": self.probability,
            "p_bearish": None if self.probability is None else 1 - self.probability,
            "baseline_bullish": self.baseline, "forecasts_scored": self.scored,
            "markov_brier": self.markov_loss / self.scored if self.scored else None,
            "baseline_brier": self.baseline_loss / self.scored if self.scored else None,
        }

    def _count(self, pair, amount):
        self.unconditional[pair[1]] += amount
        if all(pair):
            self.transitions[pair] += amount


def parallel(upper, lower, initial, current, settings):
    scale = max(abs(upper.slope), abs(lower.slope))
    return (abs(upper.slope - lower.slope) <= scale * settings.slope_tolerance
            and abs(current - initial) <= initial * settings.width_tolerance)


class Channel:
    def __init__(self):
        self.key = None
        self.upper = self.lower = None
        self.broken = False

    def update(self, swings, time, close, tolerance, tick, settings):
        highs, lows = swings.pivots[1], swings.pivots[-1]
        if len(highs) < 2 or len(lows) < 2:
            return "no_channel", 0, None
        key = (*highs, *lows)
        if key != self.key:
            self.key = key
            self.upper, self.lower = line(*highs), line(*lows)
            self.broken = False
        upper, lower = self.upper.at(time), self.lower.at(time)
        start = max(highs[0].time, lows[0].time)
        initial = self.upper.at(start) - self.lower.at(start)
        width = upper - lower
        if min(width, initial) < tick:
            return "no_channel", 0, None

        side = swings.trend(tolerance)
        if not parallel(self.upper, self.lower, initial, width, settings):
            label = ("converging" if width < initial else
                     "expanding" if width > initial else "irregular")
            return label, 0, (lower, upper)
        if not side:
            return "irregular", 0, (lower, upper)
        buffer = settings.break_ticks * tick
        self.broken |= close < lower - buffer or close > upper + buffer
        if self.broken:
            return "broken", 0, None
        return ("ascending" if side > 0 else "descending"), side, (lower, upper)


@dataclass(frozen=True)
class Pattern:
    name: str
    start: int
    end: int
    trigger: PriceLine
    extreme: float
    last: float
    depth: float
    opposite: PriceLine | None = None


def pattern_for(legs, bars, side, tick, settings):
    name = settings.pattern
    count = {"double": 3, "flag": 5, "triangle": 4, "rectangle": 4, "head_shoulders": 5}[name]
    if len(legs) < count:
        return None
    points = tuple(legs)[-count:]
    first, last = points[0], points[-1]
    if not 2 * M5 <= last.time - first.time <= settings.setup_bars * M5:
        return None
    lows = [p for p in points if p.side == -side]
    highs = [p for p in points if p.side == side]
    if len(lows) < 2:
        return None
    adverse = min(lows, key=lambda p: side * p.price)
    minimum = 6 * tick
    if name == "double" and first.side == last.side == -side:
        neckline = side * max(side * extreme(b, side) for b in bars if first.time < b.time < last.time)
        depth = side * (neckline - adverse.price)
        if depth >= minimum and abs(first.price - last.price) <= max(3 * tick, 0.15 * depth):
            return Pattern(name, first.time, last.time, horizontal(last.time, neckline),
                           adverse.price, last.price, depth)
    elif name == "head_shoulders" and first.side == last.side == -side:
        neckline = line(*highs)
        head = lows[1]
        depth = side * (neckline.at(head.time) - head.price)
        shoulder = max(3 * tick, 0.15 * depth)
        if (depth >= minimum and abs(first.price - last.price) <= shoulder
                and min(side * (p.price - head.price) for p in (first, last)) >= shoulder
                and all(side * (neckline.at(p.time) - p.price) >= minimum for p in (first, last))):
            return Pattern(name, first.time, last.time, neckline, head.price, last.price, depth)
    elif name == "flag" and first.side == last.side == -side:
        ceiling, floor_line = line(*highs), line(*lows[1:])
        impulse = side * (highs[0].price - first.price)
        start = lows[1].time
        width_start = side * (ceiling.at(start) - floor_line.at(start))
        width_end = side * (ceiling.at(last.time) - floor_line.at(last.time))
        correction = side * (highs[0].price - min(lows[1:], key=lambda p: side * p.price).price)
        if (2 * M5 <= highs[0].time - first.time <= 12 * M5
                and impulse >= 12 * tick and minimum <= correction <= 0.62 * impulse
                and side * ceiling.slope < 0 and side * floor_line.slope < 0
                and min(width_start, width_end) >= tick
                and parallel(ceiling, floor_line, width_start, width_end, settings)):
            return Pattern(name, first.time, last.time, ceiling, lows[-1].price, lows[-1].price, impulse, floor_line)
    elif name in ("triangle", "rectangle"):
        ceiling, floor_line = line(*highs), line(*lows)
        start = max(highs[0].time, lows[0].time)
        width_start = side * (ceiling.at(start) - floor_line.at(start))
        width_end = side * (ceiling.at(last.time) - floor_line.at(last.time))
        shrinking = (side * ceiling.slope <= 0 <= side * floor_line.slope
                     and width_end <= 0.8 * width_start)
        flat = all(abs(sequence[-1].price - sequence[0].price) <= max(3 * tick, 0.15 * width_start)
                   for sequence in (highs, lows))
        valid = shrinking if name == "triangle" else flat and abs(width_end - width_start) <= 0.25 * width_start
        if width_start >= minimum and width_end >= tick and valid:
            return Pattern(name, first.time, last.time, ceiling, adverse.price, lows[-1].price, width_start, floor_line)
    return None


def on_grid(price, side, tick):
    ticks = side * price / tick
    return side * ceil(ticks - 1e-9) * tick


class Quotes:
    def __init__(self, bar, point, slippage):
        self.bar = bar
        self.spread = bar.spread_points * point
        self.slippage = slippage

    def opening(self, transaction):
        return self.bar.open + (self.spread if transaction > 0 else 0)

    def extreme(self, direction, transaction):
        return extreme(self.bar, direction) + (self.spread if transaction > 0 else 0)


@dataclass
class Setup:
    side: int
    start: int
    extreme: float
    pattern: Pattern | None = None
    breakout: int | None = None
    retest: bool = False
    level: float | None = None
    micro_seen: bool = False
    micro_broken: bool = False

    @property
    def id(self):
        return f"{self.start}-{self.side}"


@dataclass
class Order:
    setup_id: str
    side: int
    expires: int
    stop: float
    target: float | None
    trigger: float
    limit: float
    kind: str
    activated: bool = False
    bid_floor: float | None = None
    bid_ceiling: float | None = None

    def check(self, quotes):
        side = self.side
        opening = quotes.opening(side)
        if self.kind == "market":
            return opening + side * quotes.slippage, True, opening
        if self.kind in ("stop", "stop_limit") and not self.activated:
            at_open = side * (opening - self.trigger) >= 0
            if not at_open and side * (quotes.extreme(side, side) - self.trigger) < 0:
                return None
            self.activated = True
            reference = opening if at_open else self.trigger
            fill = reference + side * quotes.slippage
            if self.kind == "stop" or side * (fill - self.limit) <= 0:
                return fill, at_open, reference
            if not at_open:
                return None

        if side * (opening - self.limit) <= 0:
            return opening, True, opening
        if side * (quotes.extreme(-side, side) - self.limit) < 0:
            return self.limit, False, self.limit
        return None


@dataclass
class Position:
    order: Order
    time: int
    entry: float
    stop: float
    target: float
    lots: Decimal
    remaining: Decimal
    trim: Decimal | None
    partial_target: float | None
    initial_risk: float
    pnl: float


class Trades:
    def __init__(self, market, settings):
        self.settings = settings
        self.point = market["point"]
        self.tick = market["tick_size"]
        self.contract = market["contract_size"]
        self.stop_distance = (market.get("stops_level") or 0) * self.point
        self.minimum, self.maximum, self.step = (
            Decimal(str(market[key])) for key in ("volume_min", "volume_max", "volume_step")
        )
        self.order = self.position = None
        self.total = self.wins = 0
        self.net = self.total_r = 0.0

    def size(self, unit_risk):
        allowed = min(self.maximum, Decimal(str(self.settings.risk_cash / unit_risk)))
        if allowed < self.minimum:
            return None
        return self.minimum + ((allowed - self.minimum) // self.step) * self.step

    def partial_size(self, lots):
        half = (lots / 2 // self.step) * self.step
        if (half >= self.minimum and lots - half >= self.minimum
                and (half - self.minimum) % self.step == 0):
            return half
        return None

    def cancel(self, outputs, reason):
        if self.order:
            outputs.append(Record("order_canceled", {"setup_id": self.order.setup_id, "reason": reason}))
            self.order = None

    def enter(self, order, price, at_open, reference, quotes, outputs):
        p, side = self.settings, order.side
        price = on_grid(price, side, self.tick)
        risk = side * (price - order.stop)
        target = order.target if order.target is not None else price + side * risk * p.reward_risk
        target = on_grid(target, side, self.tick)
        unit_risk = (risk + quotes.slippage) * self.contract + 2 * p.commission
        reason, lots, trim, partial_target = None, None, None, None
        chart_bid = reference - (quotes.spread if side > 0 else 0)
        exit_quote = reference - side * quotes.spread
        stop_distance = side * (exit_quote - order.stop)
        target_distance = side * (target - exit_quote)
        if ((order.bid_floor is not None and comparison(chart_bid - order.bid_floor, 0) < 0)
                or (order.bid_ceiling is not None and comparison(chart_bid - order.bid_ceiling, 0) > 0)):
            reason = "execution_price_outside_entry_area"
        elif (min(price, order.stop, target) <= 0 or min(risk, stop_distance) <= 0
              or stop_distance + PRICE_EPSILON < self.stop_distance):
            reason = "invalid_stop_at_execution"
        elif side * (target - price) <= 0:
            reason = "target_behind_execution_price"
        elif target_distance + PRICE_EPSILON < self.stop_distance:
            reason = "target_inside_broker_minimum_distance"
        else:
            lots = self.size(unit_risk)
            if lots is None:
                reason = "risk_budget_below_minimum_lot"
            elif p.management.startswith("partial"):
                trim = self.partial_size(lots)
                partial_target = on_grid(price + side * risk, side, self.tick)
                if trim is None:
                    reason = "partial_exit_below_minimum_lot"
                elif side * (target - partial_target) <= 0:
                    reason = "structural_target_before_1r"
        if reason:
            outputs.append(Record("order_rejected", {"setup_id": order.setup_id, "reason": reason,
                                                     "execution_price": price}))
            return
        self.position = Position(order, quotes.bar.time, price, order.stop, target, lots, lots,
                                 trim, partial_target, unit_risk * float(lots), -p.commission * float(lots))
        outputs.extend([
            Marker("entry", price, ("Long" if side > 0 else "Short") + f" {lots:f} lots",
                   LONG if side > 0 else SHORT),
            Record("entry", {
                "setup_id": order.setup_id, "side": side, "order_type": order.kind, "price": price,
                "lots": float(lots), "stop": order.stop, "target": target, "partial_target": partial_target,
                "initial_risk_usd": self.position.initial_risk, "spread": quotes.spread,
                "commission_per_lot": p.commission, "slippage": quotes.slippage, "at_bar_open": at_open,
            }),
        ])

    def exit(self, price, reason, outputs, volume=None):
        pos = self.position
        volume = pos.remaining if volume is None else volume
        side = pos.order.side
        pos.pnl += (side * (price - pos.entry) * self.contract - self.settings.commission) * float(volume)
        pos.remaining -= volume
        fields = {
            "setup_id": pos.order.setup_id, "price": price, "lots": float(volume), "reason": reason,
            "remaining_lots": float(pos.remaining), "net_pnl_usd": pos.pnl,
        }
        outputs.append(Marker("exit", price, reason, NEUTRAL))
        if pos.remaining:
            pos.trim = None
            outputs.append(Record("partial_exit", fields))
        else:
            result_r = pos.pnl / pos.initial_risk
            self.total += 1
            self.wins += pos.pnl > 0
            self.net += pos.pnl
            self.total_r += result_r
            fields.update(result_r=result_r, closed_trades=self.total, wins=self.wins,
                          total_net_pnl_usd=self.net, mean_r=self.total_r / self.total)
            outputs.append(Record("exit", fields))
            self.position = None

    def update(self, bar, outputs):
        quotes = Quotes(bar, self.point, self.settings.slippage_ticks * self.tick)
        if quotes.spread < 0:
            self.cancel(outputs, "invalid_spread")
            return
        at_open = True
        if self.order and bar.time >= self.order.expires:
            self.cancel(outputs, "expired")
        if self.order:
            active = self.order.activated
            fill = self.order.check(quotes)
            if fill is not None:
                order, self.order = self.order, None
                price, at_open, reference = fill
                self.enter(order, price, at_open, reference, quotes, outputs)
            elif self.order.activated and not active:
                outputs.append(Record("stop_limit_triggered", {"setup_id": self.order.setup_id}))
        pos = self.position
        if pos is None:
            return

        side = pos.order.side
        opening = quotes.opening(-side)
        if at_open and side * (opening - pos.stop) <= 0:
            self.exit(max(self.tick, on_grid(opening - side * quotes.slippage, -side, self.tick)), "Stop", outputs)
            return
        if at_open and side * (opening - pos.target) >= 0:
            if pos.trim:
                self.exit(opening, "Partial 1R", outputs, pos.trim)
            self.exit(opening, "Target", outputs)
            return
        if at_open and pos.trim and side * (opening - pos.partial_target) >= 0:
            self.exit(opening, "Partial 1R", outputs, pos.trim)
        if at_open and bar.time >= pos.time + 48 * M5:
            self.exit(max(self.tick, on_grid(opening - side * quotes.slippage, -side, self.tick)), "Time exit", outputs)
            return

        adverse, favorable = quotes.extreme(-side, -side), quotes.extreme(side, -side)
        if side * (adverse - pos.stop) <= 0:
            if not at_open or side * (favorable - (pos.partial_target if pos.trim else pos.target)) >= 0:
                outputs.append(Record("ambiguous_bar", {
                    "setup_id": pos.order.setup_id,
                    "resolution": "stop_first" if at_open else "intrabar_entry_stop_assumed",
                }))
            self.exit(max(self.tick, pos.stop - side * quotes.slippage), "Stop", outputs)
        elif at_open:
            if pos.trim and side * (favorable - pos.partial_target) >= 0:
                self.exit(pos.partial_target, "Partial 1R", outputs, pos.trim)
            if side * (favorable - pos.target) >= 0:
                self.exit(pos.target, "Target", outputs)

    def trail(self, pivots, swings, bar, tolerance, outputs):
        pos = self.position
        if pos is None or not self.settings.management.endswith("trail"):
            return
        side = pos.order.side
        adverse = swings.pivots[-side]
        if len(adverse) == 2 and adverse[-1] in pivots:
            new = on_grid(adverse[-1].price - side * self.settings.stop_ticks * self.tick, -side, self.tick)
            close = bar.close + (bar.spread_points * self.point if side < 0 else 0)
            if (bar.spread_points >= 0 and comparison(side * (adverse[-1].price - adverse[0].price), tolerance) > 0
                    and side * (new - pos.stop) > 0 and side * (close - new) > 0
                    and side * (close - new) + PRICE_EPSILON >= self.stop_distance):
                pos.stop = new
                outputs.append(Record("trail", {"setup_id": pos.order.setup_id, "stop": new,
                                                 "effective_time": bar.time + M5}))


def confirmation(method, bar, previous, side, level, swing, buffer, tick):
    if method == "prior_bar":
        return side * (bar.close - extreme(previous, side)) > buffer
    if method == "pattern_level":
        return level is not None and side * (bar.close - level) > buffer
    if method == "swing":
        return swing is not None and side * (bar.close - swing.price) > buffer
    if method == "engulfing":
        return (direction(bar) == side and direction(previous) == -side
                and side * (bar.open - previous.close) <= 0
                and side * (bar.close - previous.open) >= 0)
    body = abs(bar.close - bar.open)
    span = bar.high - bar.low
    wick = min(bar.open, bar.close) - bar.low if side > 0 else bar.high - max(bar.open, bar.close)
    return (direction(bar) == side and span > 0 and body <= span / 3
            and wick >= 2 * max(body, tick) and side * (bar.close - (bar.high + bar.low) / 2) >= span / 6)


class Study:
    def __init__(self, market, settings):
        if market is None or market.get("period") != M5:
            raise ValueError("Markov Trend Channel requires an M5 chart or M5 Replay snapshot")
        if (market.get("currency_base") not in ("EUR", "XAU") or market.get("currency_profit") != "USD"
                or market.get("chart_mode", 0) != 0):
            raise ValueError("Choose a broker EUR/USD or XAU/USD symbol with bid-based candles")
        fields = ("point", "tick_size", "contract_size", "volume_min", "volume_max", "volume_step")
        if not all(market.get(key, 0) > 0 for key in fields) or market.volume_max < market.volume_min:
            raise ValueError("Broker point, tick, contract and lot metadata are required")
        if settings.markov_min_row > settings.markov_window:
            raise ValueError("markov_min_row cannot exceed markov_window")
        self.p = settings
        self.tick = market.tick_size
        self.equal = settings.equal_ticks * self.tick
        self.buffer = settings.break_ticks * self.tick
        self.aggregates = {period: ClosedCandles(period) for period in (M15, H1)}
        self.swings = {period: Swings(settings.pivot_strength) for period in (M5, M15, H1)}
        self.legs = deque(maxlen=5)
        self.markov = Markov(settings.markov_window, settings.markov_min_row)
        self.channel = Channel()
        self.trades = Trades(market, settings)
        self.setup = self.previous = self.context = None
        self.in_zone = 0
        self.streak = {-1: 1, 1: 1}
        self.micro_end = {-1: None, 1: None}
        self.last_h1 = self.last_m15 = None
        self.channel_side, self.bounds = 0, None
        self.active_plots = set()
        self.started_reporting = False

    def emit_plot(self, outputs, key, value, color, title):
        if value is not None or key in self.active_plots:
            outputs.append(Plot(key, value, color=color, title=title,
                                target="pane" if key.endswith("bullish") else "overlay", line_breaks=True))
            if value is None:
                self.active_plots.discard(key)
            else:
                self.active_plots.add(key)

    def update_context(self, bar, outputs, reporting):
        p = self.p
        now = bar.time + M5
        m15 = self.aggregates[M15].update(bar)
        h1 = self.aggregates[H1].update(bar)
        if m15 is not None:
            self.last_m15 = m15.time + M15
            self.swings[M15].update(m15)
            report = self.markov.update(m15, scoring=reporting)
            outputs.append(Record("markov", report))
            self.emit_plot(outputs, "p_bullish", report["p_bullish"], LONG, "Markov P(bull)")
            self.emit_plot(outputs, "baseline_bullish", report["baseline_bullish"], NEUTRAL, "Baseline P(bull)")
        if h1 is not None:
            self.last_h1 = h1.time + H1
            self.swings[H1].update(h1)
        h1_fresh = self.last_h1 is not None and now < self.last_h1 + H1
        m15_fresh = self.last_m15 is not None and now < self.last_m15 + M15
        if not m15_fresh:
            self.emit_plot(outputs, "p_bullish", None, LONG, "Markov P(bull)")
            self.emit_plot(outputs, "baseline_bullish", None, NEUTRAL, "Baseline P(bull)")
        trend = self.swings[H1].trend(self.equal) if h1_fresh else 0
        label, side, bounds = ("no_channel", 0, None)
        if m15_fresh:
            label, side, bounds = self.channel.update(self.swings[M15], now, bar.close, self.equal, self.tick, p)
        key = (trend, label, self.channel.key, h1_fresh, m15_fresh)
        if reporting and (key != self.context or not self.started_reporting):
            fields = {
                "h1_trend": STRUCTURE[trend], "h1_close_time": self.last_h1,
                "m15_structure": STRUCTURE[self.swings[M15].trend(self.equal) if m15_fresh else 0],
                "m15_close_time": self.last_m15, "channel": label,
                "lower": bounds[0] if bounds else None, "upper": bounds[1] if bounds else None,
            }
            for name, pair in (("high", self.swings[H1].pivots[1]), ("low", self.swings[H1].pivots[-1])):
                if len(pair) == 2:
                    fields[f"prior_{name}"], fields[f"latest_{name}"] = pair[0].price, pair[-1].price
                    fields[f"prior_{name}_time"], fields[f"latest_{name}_time"] = pair[0].time, pair[-1].time
            if self.channel.key:
                for name, pivot in zip(("prior_high", "latest_high", "prior_low", "latest_low"), self.channel.key):
                    fields[f"m15_{name}"], fields[f"m15_{name}_time"] = pivot.price, pivot.time
            outputs.append(Record("context", fields))
        self.context = key
        self.emit_plot(outputs, "channel_lower", bounds[0] if bounds else None, "#5b9ebc", "M15 channel low")
        self.emit_plot(outputs, "channel_upper", bounds[1] if bounds else None, "#5b9ebc", "M15 channel high")
        self.channel_side, self.bounds = side, bounds
        prob = self.markov.probability
        favorable = prob if side > 0 or prob is None else 1 - prob
        return side if (side == trend and
                        (not p.markov_filter or favorable is not None and favorable >= p.markov_threshold)) else 0

    def update_legs(self, pivots):
        if len(pivots) == 2:
            # Outside candles provide both swings, with no observable order for their pattern legs.
            self.legs.clear()
        elif pivots:
            pivot = pivots[0]
            if self.legs and self.legs[-1].side == pivot.side:
                if pivot.side * (pivot.price - self.legs[-1].price) > 0:
                    self.legs[-1] = pivot
            else:
                self.legs.append(pivot)

    def cancel_setup(self, reason, outputs):
        if self.setup is not None:
            outputs.append(Record("setup_canceled", {"setup_id": self.setup.id, "reason": reason}))
            self.setup = None

    def zone(self, side, bounds):
        lower, upper = bounds
        area = (upper - lower) * self.p.zone_fraction
        return (lower - self.buffer, lower + area) if side > 0 else (upper - area, upper + self.buffer)

    def micro(self, bar, side, outputs):
        setup = self.setup
        previous = self.previous
        for direction_ in (1, -1):
            if previous is not None and direction_ * (extreme(bar, direction_) - extreme(previous, direction_)) <= 0:
                self.streak[direction_] += 1
            else:
                self.streak[direction_] = 1
            if self.streak[direction_] >= 5:
                self.micro_end[direction_] = bar.time
        if setup is None:
            return
        if self.streak[side] >= 5 or self.micro_end[side] == bar.time - M5:
            if not setup.micro_seen:
                setup.micro_seen = True
                outputs.append(Record("microchannel", {"setup_id": setup.id, "side": -side,
                                                        "last_bar": self.micro_end[side], "min_bars": 5}))
        if (setup.micro_seen and not setup.micro_broken and previous is not None
                and self.micro_end[side] == bar.time - M5
                and side * (bar.close - extreme(previous, side)) > self.buffer):
            setup.micro_broken = True
            outputs.append(Record("microchannel_break", {"setup_id": setup.id, "side": side}))

    def submit(self, setup, bar, level, outputs):
        p, side, pattern = self.p, setup.side, setup.pattern
        swings = self.swings[M5].pivots[-side]
        adverse = pattern.extreme if pattern else setup.extreme
        if p.stop == "last_pivot":
            if pattern:
                adverse = pattern.last
            elif swings and swings[-1].time >= setup.start:
                adverse = swings[-1].price
            else:
                self.cancel_setup("missing_confirmed_stop_pivot", outputs)
                return
        stop = on_grid(adverse - side * p.stop_ticks * self.tick, -side, self.tick)
        channel_target = self.bounds[1] if side > 0 else self.bounds[0]
        target_mode = p.target
        if p.management.startswith("partial") and target_mode in ("risk", "measured"):
            target_mode = "channel"
        if target_mode == "channel":
            target = channel_target
        elif target_mode == "swing":
            higher = self.swings[H1].pivots[side]
            target = higher[-1].price if higher else None
        elif target_mode == "consolidation":
            target = level if pattern and pattern.name in ("flag", "triangle", "rectangle") else None
        elif target_mode == "measured":
            target = level + side * pattern.depth if pattern and pattern.name in ("double", "head_shoulders") else None
        else:
            target = None
        if target is None and target_mode != "risk":
            self.cancel_setup("missing_selected_target", outputs)
            return
        if target is not None:
            target = on_grid(target, -side, self.tick)
        spread = bar.spread_points * self.trades.point if side > 0 else 0
        trigger = on_grid(bar.close + spread + side * max(self.tick, self.buffer), side, self.tick)
        limit = on_grid(level + spread, -side, self.tick)
        if p.order == "stop_limit":
            limit = on_grid(trigger + side * 2 * self.tick, side, self.tick)
        bid_floor = bid_ceiling = None
        if p.entry == "zone":
            bid_floor, bid_ceiling = self.zone(side, self.bounds)
        elif pattern and p.order != "limit":
            if side > 0:
                bid_floor = level + self.buffer
            else:
                bid_ceiling = level - self.buffer
        self.trades.order = Order(setup.id, side, bar.time + (p.setup_bars + 1) * M5,
                                  stop, target, trigger, limit, p.order,
                                  bid_floor=bid_floor, bid_ceiling=bid_ceiling)
        outputs.extend([
            Marker("candidate", level, "Long candidate" if side > 0 else "Short candidate", LONG if side > 0 else SHORT),
            Record("candidate", {
                "setup_id": setup.id, "decision_time": bar.time + M5, "side": side,
                "entry_method": p.entry, "pattern": pattern.name if pattern else None,
                "level": level, "stop": stop, "target_mode": target_mode, "structural_target": target,
                "p_bullish": self.markov.probability, "microchannel": setup.micro_seen,
                "microchannel_break": setup.micro_broken, "order_type": p.order,
                "trigger": trigger if p.order in ("stop", "stop_limit") else None,
                "limit": limit if p.order in ("limit", "stop_limit") else None,
                "executable_bid_floor": bid_floor, "executable_bid_ceiling": bid_ceiling,
                "order_expires": self.trades.order.expires,
            }),
        ])
        self.setup = None

    def check_setup(self, bar, bars, side, touch, pivots, outputs):
        p, setup = self.p, self.setup
        if setup:
            if setup.side != side:
                self.cancel_setup("filter_or_channel_changed", outputs)
            elif bar.time >= setup.start + p.setup_bars * M5:
                self.cancel_setup("expired", outputs)
        if touch and self.in_zone != side and self.setup is None and not (self.trades.order or self.trades.position):
            self.setup = Setup(side, bar.time, extreme(bar, -side))
            outputs.append(Record("zone_touch", {"setup_id": self.setup.id, "side": side,
                                                  "zone_edge": self.bounds[0 if side > 0 else 1]}))
        self.in_zone = side if touch else 0
        self.micro(bar, side, outputs)
        setup = self.setup
        if setup is None:
            return None

        now = bar.time + M5
        if side * (extreme(bar, -side) - setup.extreme) < 0:
            setup.extreme = extreme(bar, -side)
        needs_pattern = (p.entry in ("breakout", "retest") or
                         p.entry == "confirmation" and p.confirmation == "pattern_level")
        if needs_pattern and not setup.breakout and (pivots or setup.pattern is None):
            pattern = pattern_for(self.legs, bars, side, self.tick, p)
            if pattern and pattern.end >= setup.start and setup.pattern != pattern:
                setup.pattern = pattern
                outputs.append(Record("pattern", {
                    "setup_id": setup.id, "pattern": pattern.name, "start": pattern.start, "end": pattern.end,
                    "confirmed_at": now, "level": pattern.trigger.at(now), "extreme": pattern.extreme,
                    "depth": pattern.depth,
                }))
        pattern = setup.pattern
        level = pattern.trigger.at(now) if pattern else None
        if pattern and side * (bar.close - pattern.extreme) < -self.buffer:
            self.cancel_setup("pattern_invalidated", outputs)
            return None
        if pattern and pattern.opposite is not None and setup.breakout is None:
            opposite = pattern.opposite.at(now)
            if side * (level - opposite) < self.tick or side * (bar.close - opposite) < -self.buffer:
                self.cancel_setup("pattern_boundary_failed", outputs)
                return None
        if setup.breakout is not None:
            level = setup.level
            if bar.time > setup.breakout + 6 * M5 or side * (bar.close - level) < -max(self.buffer, 2 * self.tick):
                self.cancel_setup("retest_expired_or_failed", outputs)
                return None
            tolerance = max(self.buffer, 2 * self.tick)
            if not setup.retest and bar.low <= level + tolerance and bar.high >= level - tolerance:
                setup.retest = True
                outputs.append(Record("retest_touch", {"setup_id": setup.id, "level": level}))

        ready = False
        if p.entry == "zone":
            ready = touch
        elif p.entry == "confirmation":
            swings = self.swings[M5].pivots[side]
            ready = bar.time > setup.start and confirmation(p.confirmation, bar, self.previous, side, level,
                                                             swings[-1] if swings else None, self.buffer, self.tick)
        elif setup.breakout is not None:
            ready = (setup.retest and side * (bar.close - level) > self.buffer
                     and side * (bar.close - extreme(self.previous, side)) > self.buffer)
        elif pattern and self.previous:
            crossed = (side * (bar.close - level) > self.buffer and
                       side * (self.previous.close - pattern.trigger.at(bar.time)) <= self.buffer)
            if crossed and p.entry == "retest":
                setup.breakout, setup.level = bar.time, level
                outputs.append(Record("breakout_close", {"setup_id": setup.id, "level": level, "close": bar.close}))
            else:
                ready = crossed
        if ready and (p.microchannel != "require" or setup.micro_seen):
            if level is None:
                zone_edge = self.bounds[0 if side > 0 else 1]
                level = zone_edge if p.entry == "zone" else bar.close
            self.submit(setup, bar, level, outputs)
        return level

    def update(self, ctx, bar):
        outputs = []
        if self.previous is not None and bar.time != self.previous.time + M5:
            self.cancel_setup("m5_gap", outputs)
            self.trades.cancel(outputs, "m5_gap")
            self.legs.clear()
            self.swings[M5].window.clear()
            self.previous = None
            self.in_zone = 0
            self.micro_end = {-1: None, 1: None}
        previous_bounds, previous_side = self.bounds, self.channel_side
        if ctx.reporting:
            self.trades.update(bar, outputs)
        side = self.update_context(bar, outputs, ctx.reporting)
        if self.trades.order and self.trades.order.side != side:
            self.trades.cancel(outputs, "filter_or_channel_changed")
        pivots = self.swings[M5].update(bar)
        self.update_legs(pivots)
        if not ctx.reporting:
            self.micro(bar, 0, outputs)
            self.previous = bar
            return None
        self.started_reporting = True
        self.trades.trail(pivots, self.swings[M5], bar, self.equal, outputs)
        touch = False
        if side and side == previous_side and previous_bounds and self.previous is not None:
            bottom, top = self.zone(side, previous_bounds)
            touch = bar.low <= top and bar.high >= bottom
        trigger = self.check_setup(bar, ctx.bars.last(self.p.setup_bars + self.p.pivot_strength + 1),
                                   side, touch, pivots, outputs)
        order = self.trades.order
        if order and order.kind != "market":
            trigger = order.limit if order.kind == "limit" or order.activated else order.trigger
        self.emit_plot(outputs, "trigger", trigger, "#d8ad66", "M5 trigger")
        pos = self.trades.position
        self.emit_plot(outputs, "stop", pos.stop if pos else None, SHORT, "Simulated stop")
        self.emit_plot(outputs, "target", pos.target if pos else None, LONG, "Simulated target")
        self.previous = bar
        return outputs


def on_bar(ctx):
    if "study" not in ctx.state:
        ctx.state["study"] = Study(ctx.market, ctx.parameters)
    if ctx.provisional:
        return None
    return ctx.state["study"].update(ctx, ctx.bars[-1])
