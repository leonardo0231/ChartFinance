"""Market structure and simulated limit-entry overlay for the ChartFinance editor."""

META = indicator(
    title="Price Action Signals",
    overlay=True,
    warmup_bars=62,
    parameters={
        "strength": {**Int(3, min=1, max=30), "title": "Pivot confirmation bars"},
        "depth": {**Float(0.705, min=0.3, max=0.9), "title": "Limit entry retracement"},
        "rr": {**Float(3.0, min=1.0, max=10.0), "title": "Final target (R multiple)"},
        "bufferAtr": {**Float(0.2, min=0.0, max=3.0), "title": "Stop buffer beyond leg origin (ATR)"},
        "minRiskAtr": {**Float(0.5, min=0.1, max=5.0), "title": "Minimum stop distance (ATR)"},
        "maxRiskAtr": {**Float(4.0, min=0.5, max=20.0), "title": "Maximum stop distance (ATR)"},
        "breakeven": {**Bool(True), "title": "Move stop to entry after TP1"},
    },
    outputs=("pending_entry", "pending_stop", "pending_target", "entry", "stop", "target1", "target2",
             "buy_limit_armed", "sell_limit_armed", "long_signal", "short_signal"),
)

BULL = "#38bfa7"
BEAR = "#e0607e"
LIMIT = "#7b8cde"
NEUTRAL = "#a6a2b4"
ATR_LENGTH = 14
HIDDEN_PLOTS = {
    "buy_limit_armed": "Buy limit armed",
    "sell_limit_armed": "Sell limit armed",
    "long_signal": "Long signal price",
    "short_signal": "Short signal price",
}


class Swing:
    def __init__(self, price, opposite, time):
        self.time = time
        self.price = price
        self.opposite = opposite
        self.taken = False


class Setup:
    def __init__(self, side, origin, extreme, time):
        self.time = time
        self.side = side
        self.origin = origin
        self.extreme = extreme
        self.touched = False

    def retracement(self, depth):
        return self.extreme + (self.origin - self.extreme) * depth

    def stop_price(self, atr, settings):
        return self.origin - self.side * settings.bufferAtr * atr


class Position:
    def __init__(self, side, entry, stop, rr, time):
        self.time = time
        self.initial_stop = stop
        self.side = side
        self.entry = entry
        self.stop = stop
        risk = abs(entry - stop)
        self.target1 = entry + side * risk
        self.target2 = entry + side * risk * rr
        self.tp1_done = False


def bar_atr(ctx, bar, state):
    previous = ctx.close[-2] if ctx.bars.count > 1 else bar.close
    true_range = max(bar.high - bar.low, abs(bar.high - previous), abs(bar.low - previous))
    if "atr" in state:
        alpha = 1.0 / ATR_LENGTH
        state["atr"] = alpha * true_range + (1 - alpha) * state["atr"]
    else:
        samples = state.setdefault("true_ranges", [])
        samples.append(true_range)
        if len(samples) == ATR_LENGTH:
            state["atr"] = mean(samples)
            state.pop("true_ranges")
    return state.get("atr")


def confirmed_pivot(values, strength, side):
    window = values.last(2 * strength + 1)
    if len(window) != 2 * strength + 1:
        return None
    center = window[strength]
    if all(side * (center - price) > 0 for index, price in enumerate(window) if index != strength):
        return center
    return None


def reached(side, extreme, level):
    return side * (extreme - level) >= 0


def risk_allowed(distance, atr, settings):
    return atr is not None and settings.minRiskAtr * atr <= distance <= settings.maxRiskAtr * atr


def transparent(color, percent):
    return color + format(((100 - percent) * 255 + 50) // 100, "02x")


def plot_levels(setup, position, pending, atr, settings):
    limit = setup.retracement(settings.depth) if pending else None
    stop = setup.stop_price(atr, settings) if pending else None
    target = limit + setup.side * abs(limit - stop) * settings.rr if pending else None

    def level(id, value, title, color, width=1):
        return Plot(id, value, color, title=title, width=width, price_labels=False, line_breaks=True)

    return [
        level("pending_entry", limit, "Pending limit entry", LIMIT, 2),
        level("pending_stop", stop, "Pending stop loss", transparent(BEAR, 40)),
        level("pending_target", target, "Pending TP2", transparent(BULL, 40)),
        level("entry", position.entry if position else None, "Entry", "#d8d4e6", 2),
        level("stop", position.stop if position else None, "Stop loss", BEAR, 2),
        level("target1", position.target1 if position and not position.tp1_done else None,
              "TP1 (1R)", transparent(BULL, 30)),
        level("target2", position.target2 if position else None, "TP2", BULL, 2),
    ]


def event(side, label):
    suffix = "long" if side == 1 else "short"
    is_target = label in ("TP1", "TP2")
    location = "abovebar" if (side == 1) == is_target else "belowbar"
    if label in ("LONG", "SHORT"):
        return Shape(suffix, "triangleup" if side == 1 else "triangledown", location,
                     "small", BULL if side == 1 else BEAR, label)
    style, color = ("diamond", BULL) if is_target else ("xcross", BEAR) if label == "SL" else ("circle", NEUTRAL)
    return Shape(label.lower() + "_" + suffix, style, location,
                 "tiny" if label in ("TP1", "BE") else "small", color, label)


def position_zones(position, time):
    return [
        Zone("risk", position.time, time, max(position.entry, position.initial_stop),
             min(position.entry, position.initial_stop), transparent(BEAR, 80), "Risk"),
        Zone("reward", position.time, time, max(position.entry, position.target2),
             min(position.entry, position.target2), transparent(BULL, 82), "Reward"),
    ]


def on_bar(ctx):
    bar = ctx.bars[-1]
    state, settings = ctx.state, ctx.parameters
    if ctx.provisional:
        atr_state = {"atr": state["atr"]} if "atr" in state else {"true_ranges": state.get("true_ranges", [])[:]}
        atr = bar_atr(ctx, bar, atr_state)
        return render(ctx, state.get("setup"), state.get("position"), state.get("position"), None, atr, [], {})

    atr = bar_atr(ctx, bar, state)
    swings = state.setdefault("swings", {})
    setup = state.get("setup")
    position = state.get("position")
    trend = state.get("trend", 0)
    visuals = []

    # Check the existing confirmed swings before registering newly confirmed pivots.
    new_setup = False
    for side, extreme, opposite in ((1, bar.high, bar.low), (-1, bar.low, bar.high)):
        swing = swings.get(side)
        if swing is None:
            continue
        if swing.opposite is not None and side * opposite < side * swing.opposite:
            swing.opposite = opposite
        if not swing.taken and side * (bar.close - swing.price) > 0:
            label = "BOS" if trend == side else "CHoCH"
            visuals.append(Segment(label.lower() + ("_up" if side == 1 else "_down"), swing.time,
                                   ctx.time, swing.price, swing.price, BULL if side == 1 else BEAR,
                                   label, 1 if label == "BOS" else 2))
            swing.taken = True
            trend = side
            setup = Setup(side, swing.opposite, extreme, ctx.time)
            new_setup = True

    strength = settings.strength
    high_pivot = confirmed_pivot(ctx.high, strength, 1)
    low_pivot = confirmed_pivot(ctx.low, strength, -1)
    pivot_counts = state.setdefault("pivot_counts", {1: 0, -1: 0})
    pivot_samples = state.setdefault("pivot_samples", {1: [], -1: []})
    index = ctx.bars.count
    for side, pivot, opposite, select in ((1, high_pivot, bar.low, min), (-1, low_pivot, bar.high, max)):
        if pivot is not None:
            pivot_counts[side] += 1
            # Tea leaves the source history empty on bars where the conditional call did not run.
            samples = [(i, price) for i, price in pivot_samples[side] if index - i < strength]
            samples.append((index, opposite))
            pivot_samples[side] = samples
            reference = select(price for _, price in samples) if pivot_counts[side] >= strength else None
            swings[side] = Swing(pivot, reference, ctx.bars[-strength - 1].time)

    fill = None
    if setup is not None and not new_setup:
        side = setup.side
        extreme, pullback = (bar.high, bar.low) if side == 1 else (bar.low, bar.high)
        extended = not setup.touched and side * (extreme - setup.extreme) > 0
        if extended:
            setup.extreme = extreme
        if setup.origin is not None:
            limit = setup.retracement(settings.depth)
            # An extending candle moves the limit because its intrabar order is unknown.
            if not setup.touched and not extended and reached(-side, pullback, limit):
                setup.touched = True
                if atr is not None:
                    price = min(limit, bar.open) if side == 1 else max(limit, bar.open)
                    fill = (side, price, setup.stop_price(atr, settings))
            if side * (bar.close - setup.origin) < 0:
                setup = None

    box_position = position
    if position is not None:
        side = position.side
        extreme, adverse = (bar.high, bar.low) if side == 1 else (bar.low, bar.high)
        if reached(-side, adverse, position.stop):
            at_entry = position.tp1_done and position.stop == position.entry
            visuals.append(event(side, "BE" if at_entry else "SL"))
            position = None
        else:
            if not position.tp1_done and reached(side, extreme, position.target1):
                position.tp1_done = True
                if settings.breakeven:
                    position.stop = position.entry
                if not reached(side, extreme, position.target2):
                    visuals.append(event(side, "TP1"))
            if reached(side, extreme, position.target2):
                visuals.append(event(side, "TP2"))
                position = None

    entered = None
    if fill is not None and position is None:
        side, entry, stop = fill
        risk = side * (entry - stop)
        if risk > 0 and risk_allowed(risk, atr, settings):
            position = Position(side, entry, stop, settings.rr, ctx.time)
            entered = box_position = position
            setup = None
            visuals.append(event(side, "LONG" if side == 1 else "SHORT"))
            adverse = bar.low if side == 1 else bar.high
            if reached(-side, adverse, stop):
                visuals.append(event(side, "SL"))
                position = None

    state.update(trend=trend, setup=setup, position=position)
    return render(ctx, setup, position, box_position, entered, atr, visuals, state)


def render(ctx, setup, position, box_position, entered, atr, visuals, updates):
    state, settings = ctx.state, ctx.parameters
    pending = False
    if setup is not None and setup.origin is not None and not setup.touched and position is None and atr is not None:
        risk = abs(setup.retracement(settings.depth) - setup.stop_price(atr, settings))
        pending = risk_allowed(risk, atr, settings)
    zones = state.get("limit_zones", {})
    updates["limit_zones"] = zones
    zone = None
    if pending:
        side = setup.side
        bottom, top = sorted((setup.retracement(0.618), setup.retracement(0.786)))
        zone = (setup.time, top, bottom)
        if not ctx.provisional:
            zones[side] = zone
    zone_side = entered.side if entered else setup.side if pending else None
    zone = zone if zone is not None else zones.get(zone_side)
    if zone is not None:
        start, top, bottom = zone
        id, text = ("buy_zone", "Buy limit zone") if zone_side == 1 else ("sell_zone", "Sell limit zone")
        visuals.append(Zone(id, start, ctx.time, top, bottom, transparent(LIMIT, 84), text))
    if box_position is not None:
        visuals.extend(position_zones(box_position, ctx.time))

    plots = plot_levels(setup, position, pending, atr, settings)
    previous_plots = state.get("active_plots", set())
    active_plots = {plot.id for plot in plots if plot.value is not None}
    hidden = {}
    if pending and not state.get("pending"):
        id = "buy_limit_armed" if setup.side == 1 else "sell_limit_armed"
        hidden[id] = setup.retracement(settings.depth)
    if entered:
        id = "long_signal" if entered.side == 1 else "short_signal"
        hidden[id] = entered.entry
    first_bar = ctx.bars.count == 1
    alert_plots = [Plot(id, hidden.get(id), title=title, visible=False)
                   for id, title in HIDDEN_PLOTS.items() if first_bar or id in hidden]
    updates.update(pending=pending, active_plots=active_plots)
    return [plot for plot in plots if first_bar or plot.id in active_plots or plot.id in previous_plots] + visuals + alert_plots

