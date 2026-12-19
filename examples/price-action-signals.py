"""Market structure and simulated limit-entry overlay for the ChartFinance editor."""

META = indicator(
    title="Price Action Signals",
    overlay=True,
    warmup_bars=61,
    parameters={
        "strength": Int(3, min=1, max=30),
        "depth": Float(0.705, min=0.3, max=0.9),
        "rr": Float(3.0, min=1.0, max=10.0),
        "buffer_atr": Float(0.2, min=0.0, max=3.0),
        "min_risk_atr": Float(0.5, min=0.1, max=5.0),
        "max_risk_atr": Float(4.0, min=0.5, max=20.0),
        "breakeven": Bool(True),
    },
    outputs=("pending_entry", "pending_stop", "pending_target", "zone_top", "zone_bottom",
             "entry", "stop", "target1", "target2"),
)

BULL = "#38bfa7"
BEAR = "#e0607e"
LIMIT = "#7b8cde"
NEUTRAL = "#a6a2b4"
ATR_LENGTH = 14


class Swing:
    def __init__(self, price, opposite):
        self.price = price
        self.opposite = opposite
        self.taken = False


class Setup:
    def __init__(self, side, origin, extreme):
        self.side = side
        self.origin = origin
        self.extreme = extreme
        self.touched = False

    def retracement(self, depth):
        return self.extreme + (self.origin - self.extreme) * depth

    def stop_price(self, atr, settings):
        return self.origin - self.side * settings.buffer_atr * atr


class Position:
    def __init__(self, side, entry, stop, rr):
        self.side = side
        self.entry = entry
        self.stop = stop
        risk = abs(entry - stop)
        self.target1 = entry + side * risk
        self.target2 = entry + side * risk * rr
        self.tp1_done = False


def update_atr(ctx, bar):
    state = ctx.state
    previous = ctx.close[-2] if ctx.bars.count > 1 else bar.close
    true_range = max(bar.high - bar.low, abs(bar.high - previous), abs(bar.low - previous))
    if "atr" in state:
        state["atr"] += (true_range - state["atr"]) / ATR_LENGTH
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
    if (all(side * (center - price) >= 0 for price in window[:strength])
            and all(side * (center - price) > 0 for price in window[strength + 1:])):
        return center
    return None


def reached(side, extreme, level):
    return side * (extreme - level) >= 0


def risk_allowed(distance, atr, settings):
    return atr is not None and settings.min_risk_atr * atr <= distance <= settings.max_risk_atr * atr


def plot_levels(setup, position, pending, atr, settings):
    limit = setup.retracement(settings.depth) if pending else None
    stop = setup.stop_price(atr, settings) if pending else None
    target = limit + setup.side * abs(limit - stop) * settings.rr if pending else None
    zone = sorted((setup.retracement(0.618), setup.retracement(0.786))) if pending else (None, None)
    return [
        Plot("pending_entry", limit, color=LIMIT),
        Plot("pending_stop", stop, color=BEAR),
        Plot("pending_target", target, color=BULL),
        Plot("zone_top", zone[1], color=LIMIT),
        Plot("zone_bottom", zone[0], color=LIMIT),
        Plot("entry", position.entry if position else None, color="#d8d4e6"),
        Plot("stop", position.stop if position else None, color=BEAR),
        Plot("target1", position.target1 if position and not position.tp1_done else None, color="#7edac8"),
        Plot("target2", position.target2 if position else None, color=BULL),
    ]


def on_bar(ctx):
    if ctx.provisional:
        return None
    bar = ctx.bars[-1]
    state, settings = ctx.state, ctx.parameters
    atr = update_atr(ctx, bar)
    swings = state.setdefault("swings", {})
    setup = state.get("setup")
    position = state.get("position")
    trend = state.get("trend", 0)
    markers = []

    # Check the existing confirmed swings before registering newly confirmed pivots.
    new_setup = False
    for side, extreme, opposite in ((1, bar.high, bar.low), (-1, bar.low, bar.high)):
        swing = swings.get(side)
        if swing is None:
            continue
        if side * opposite < side * swing.opposite:
            swing.opposite = opposite
        if not swing.taken and side * (bar.close - swing.price) > 0:
            label = "BOS" if trend == side else "CHoCH"
            markers.append(Marker("structure", swing.price, label, BULL if side == 1 else BEAR))
            swing.taken = True
            trend = side
            setup = Setup(side, swing.opposite, extreme)
            new_setup = True

    strength = settings.strength
    high_pivot = confirmed_pivot(ctx.high, strength, 1)
    low_pivot = confirmed_pivot(ctx.low, strength, -1)
    if high_pivot is not None:
        swings[1] = Swing(high_pivot, min(ctx.low.last(strength)))
    if low_pivot is not None:
        swings[-1] = Swing(low_pivot, max(ctx.high.last(strength)))

    fill = None
    if setup is not None and not new_setup:
        side = setup.side
        extreme, pullback = (bar.high, bar.low) if side == 1 else (bar.low, bar.high)
        extended = not setup.touched and side * (extreme - setup.extreme) > 0
        if extended:
            setup.extreme = extreme
        limit = setup.retracement(settings.depth)
        # An extending candle moves the limit. Its intrabar order of extremes is unknown.
        if not setup.touched and not extended and reached(-side, pullback, limit):
            setup.touched = True
            if atr is not None:
                price = min(limit, bar.open) if side == 1 else max(limit, bar.open)
                fill = (side, price, setup.stop_price(atr, settings))
        if side * (bar.close - setup.origin) < 0:
            setup = None

    if position is not None:
        side = position.side
        extreme, adverse = (bar.high, bar.low) if side == 1 else (bar.low, bar.high)
        if reached(-side, adverse, position.stop):
            at_entry = position.tp1_done and position.stop == position.entry
            markers.append(Marker("exit", position.stop, "BE" if at_entry else "SL", NEUTRAL if at_entry else BEAR))
            position = None
        else:
            if not position.tp1_done and reached(side, extreme, position.target1):
                position.tp1_done = True
                if settings.breakeven:
                    position.stop = position.entry
                if not reached(side, extreme, position.target2):
                    markers.append(Marker("tp1", position.target1, "TP1", BULL))
            if reached(side, extreme, position.target2):
                markers.append(Marker("target", position.target2, "TP2", BULL))
                position = None

    if fill is not None and position is None:
        side, entry, stop = fill
        risk = side * (entry - stop)
        if risk > 0 and risk_allowed(risk, atr, settings):
            position = Position(side, entry, stop, settings.rr)
            setup = None
            markers.append(Marker("fill", entry, "LONG" if side == 1 else "SHORT", BULL if side == 1 else BEAR))
            adverse = bar.low if side == 1 else bar.high
            if reached(-side, adverse, stop):
                markers.append(Marker("exit", stop, "SL", BEAR))
                position = None

    pending = False
    if setup is not None and not setup.touched and position is None and atr is not None:
        risk = abs(setup.retracement(settings.depth) - setup.stop_price(atr, settings))
        pending = risk_allowed(risk, atr, settings)
        if pending and not state.get("pending"):
            label = "BUY LIMIT" if setup.side == 1 else "SELL LIMIT"
            markers.append(Marker("armed", setup.retracement(settings.depth), label, LIMIT))

    plots = plot_levels(setup, position, pending, atr, settings)
    previous_plots = state.get("active_plots", set())
    active_plots = {plot.id for plot in plots if plot.value is not None}
    state.update(trend=trend, setup=setup, position=position, pending=pending, active_plots=active_plots)
    return [plot for plot in plots if plot.id in active_plots or plot.id in previous_plots] + markers

