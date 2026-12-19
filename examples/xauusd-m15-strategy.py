"""Closed-bar XAUUSD M15 limit plans for alerts and ordered-tick research."""

from datetime import UTC, datetime
from math import ceil, floor

META = {
    **strategy(
        title="XAUUSD M15 Price Action Confluence",
        warmup_bars=600,
        parameters={
            "combined": {**Bool(True), "title": "Require a confirmed trend pullback"},
            "entry_version": {**Choice("V3", ("V3", "V4")), "title": "Combined entry version"},
            "strength": {**Int(3, min=1, max=30), "title": "Price Action pivot confirmation bars"},
            "depth": {**Float(0.705, min=0.3, max=0.9), "title": "Preferred retest depth"},
            "entryOffsetAtr": {**Float(0.10, min=0.05, max=0.5), "title": "Pullback limit from recovery close (ATR)"},
            "rr": {**Float(3.0, min=1.0, max=10.0), "title": "Final target (R multiple)"},
            "bufferAtr": {**Float(0.2, min=0.0, max=3.0), "title": "Stop buffer beyond swing (ATR)"},
            "minRiskAtr": {**Float(0.5, min=0.1, max=5.0), "title": "Minimum stop distance (ATR)"},
            "maxRiskAtr": {**Float(4.0, min=0.5, max=20.0), "title": "Maximum stop distance (ATR)"},
            "breakeven": {**Bool(True), "title": "Move stop to entry after 1R"},
            "expiryBars": {**Int(12, min=1, max=100), "title": "Unfilled setup lifetime (bars)"},
            "luxLookback": {**Int(8, min=0, max=50), "title": "Maximum age of LuxAlgo breakout (bars)"},
            "minRewardRisk": {**Float(1.5, min=1.0, max=10.0), "title": "Minimum reward after costs (R)"},
            "estimatedCost": {**Float(0.30, min=0, max=20), "title": "Estimated round-trip cost per price unit"},
            "targetBufferAtr": {**Float(0.05, min=0.0, max=1.0), "title": "Target distance from obstacle (ATR)"},
        },
    ),
    "deployment": {"policy": "alert", "symbol": "XAUUSD", "timeframe": "M15", "parameters": {"combined": True}},
    "tick_only": True,
}


def confirmed_pivot(values, strength, side, *, delay=0, strict=True):
    window = values.last(2 * strength + 1 + delay)
    if len(window) != 2 * strength + 1 + delay:
        return None
    center = window[strength]
    left = window[:strength]
    right = window[strength + 1:2 * strength + 1]
    if all(side * (center - value) > 0 for value in right) and all(
        side * (center - value) > 0 if strict else side * (center - value) >= 0 for value in left
    ):
        return center
    return None


def update_atr(ctx, bar, state):
    previous = ctx.close[-2] if ctx.bars.count > 1 else bar.close
    true_range = max(bar.high - bar.low, abs(bar.high - previous), abs(bar.low - previous))
    if "atr" in state:
        alpha = 1.0 / 14
        state["atr"] = alpha * true_range + (1 - alpha) * state["atr"]
    else:
        seed = state.setdefault("true_ranges", [])
        seed.append(true_range)
        if len(seed) == 14:
            state["atr"] = mean(seed)
            state.pop("true_ranges")
    return state.get("atr")


def update_ema(state, key, value, period):
    previous = state.get(key, value)
    ema = previous + (value - previous) * 2 / (period + 1)
    state[key] = ema
    return ema


class Setup:
    def __init__(self, side, origin, extreme, index, time, continuation, lux_break, broken):
        self.side = side
        self.origin = origin
        self.extreme = extreme
        self.index = index
        self.time = time
        self.continuation = continuation
        self.lux_break = lux_break
        self.broken = broken


def new_structure_break(ctx, bar, latest_lux_break):
    state, strength = ctx.state, ctx.parameters.strength
    index = ctx.bars.count
    swings = state.setdefault("swings", {})
    counts = state.setdefault("pivot_counts", {1: 0, -1: 0})
    samples = state.setdefault("pivot_samples", {1: [], -1: []})
    new_setup = None
    for side, extreme, opposite, series, select in (
        (1, bar.high, bar.low, ctx.high, min),
        (-1, bar.low, bar.high, ctx.low, max),
    ):
        swing = swings.get(side)
        if swing is not None:
            level, prior_opposite, taken = swing
            origin = select(prior_opposite, opposite) if prior_opposite is not None else None
            if not taken and side * (bar.close - level) > 0:
                confluence_break = None
                if latest_lux_break is not None:
                    break_side, break_index, break_level = latest_lux_break
                    if break_side == side and index - break_index <= ctx.parameters.luxLookback:
                        confluence_break = break_level
                new_setup = Setup(side, origin, extreme, index, ctx.time, state.get("trend") == side,
                                  confluence_break, level)
                state["trend"] = side
                taken = True
            swings[side] = (level, origin, taken)

        pivot = confirmed_pivot(series, strength, side)
        if pivot is not None:
            counts[side] += 1
            # The Tea extrema functions run only on their corresponding confirmation bars.
            recent = [(i, price) for i, price in samples[side] if index - i < strength]
            recent.append((index, opposite))
            samples[side] = recent
            reference = select(price for _, price in recent) if counts[side] >= strength else None
            if ctx.parameters.combined:
                # Include every bar after the pivot, including the confirmation window.
                reference = select((ctx.low if side == 1 else ctx.high).last(strength))
            swings[side] = (pivot, reference, False)
    return new_setup


def update_lux_breaks(ctx, bar, previous_close):
    state = ctx.state
    levels = state.setdefault("lux_levels", {})
    volume = bar.real_volume or bar.tick_volume
    fast = update_ema(state, "volume_fast", volume, 5)
    slow = update_ema(state, "volume_slow", volume, 10)
    volume_qualifies = slow > 0 and 100 * (fast - slow) / slow > 20
    for side, series in ((1, ctx.high), (-1, ctx.low)):
        previous = levels.get(side)
        pivot = confirmed_pivot(series, 15, side, delay=1, strict=False)
        level = previous if pivot is None else pivot
        levels[side] = level
        if (volume_qualifies and previous is not None and previous_close is not None
                and side * (previous_close - previous) <= 0 < side * (bar.close - level)):
            state["lux_break"] = (side, ctx.bars.count, level)
    return levels, state.get("lux_break")


def update_smart_zones(ctx, bar, previous_close, atr):
    state = ctx.state
    fast = update_ema(state, "smart_fast", bar.close, 21)
    slow = update_ema(state, "smart_slow", bar.close, 55)
    trend_ema = update_ema(state, "smart_trend", bar.close, 200)
    trend = (1 if fast > slow and bar.close > trend_ema
             else -1 if fast < slow and bar.close < trend_ema else 0)
    zones = state.setdefault("smart_zones", [])
    if atr is None:
        return zones, trend

    if previous_close is not None:
        zones[:] = [zone for zone in zones if not (
            zone[0] == 1 and previous_close >= zone[1] > bar.close and bar.open > bar.close
            or zone[0] == -1 and previous_close <= zone[2] < bar.close and bar.open < bar.close
        )]
    width = 1.8 + atr * 0.15
    for side, series in ((-1, ctx.high), (1, ctx.low)):
        pivot = confirmed_pivot(series, 16, -side, strict=False)
        if pivot is None or any(abs(pivot - center) < width for _, _, _, center in zones):
            continue
        same_side = [index for index, zone in enumerate(zones) if zone[0] == side]
        if len(same_side) >= 8:
            zones.pop(same_side[0])
        zones.append((side, pivot - width, pivot + width, pivot))
    return zones, trend


def pullback(ctx, bar, atr, side, zones, lux_levels, latest_lux_break):
    """Use signed prices so long and short checks are exact mirrors."""
    state, settings = ctx.state, ctx.parameters
    if not side or not atr or ctx.bars.count < 21:
        return None, "trend unavailable"
    bars = ctx.bars.last(21)
    highs = [b.high if side > 0 else -b.low for b in bars]
    lows = [b.low if side > 0 else -b.high for b in bars]
    # V4 detects a local breakout but keeps V3's wider impulse origin.
    v4 = settings.entry_version == "V4"
    lookback = 8 if v4 else 12
    peak = max(range(12, 20), key=lambda i: (highs[i], i))
    key = (side, bars[peak].time)
    breakout = max(highs[peak-lookback:peak])
    if key == state.get("attempted") or highs[peak] <= breakout:
        return None, "no fresh impulse"
    origin = min(lows[peak-12:peak])
    span = highs[peak] - origin
    trough = min(lows[peak+1:])
    if span < 1.5 * atr or trough <= origin or ctx.time - bars[peak].time > 8 * 900:
        return None, "impulse failed or stale"
    close = side * bar.close
    fast, slow = side * state["smart_fast"], side * state["smart_slow"]
    correction = bars[peak+1:]
    broken = state.get("broken")
    # A new aligned break may restore the trend, but cannot repair this impulse.
    opposing = state.get("breaks", {}).get(-side)
    if opposing and opposing.time > bars[peak].time:
        return None, "opposite swing broken"
    if reversal(correction, side, slow, atr, highs[peak], trough, span):
        return None, "potential reversal"
    if not rejection(bar, side, fast, slow, atr, v4):
        return None, "waiting for rejection close"

    levels = [("EMA21", fast), ("EMA55", slow), ("breakout", breakout)]
    if broken and broken.side == side and ctx.time - broken.time <= 12 * 900:
        levels.append(("swing", side * broken.broken))
    if latest_lux_break:
        direction, index, price = latest_lux_break
        if direction == side and ctx.bars.count - index <= settings.luxLookback:
            levels.append(("LuxAlgo", side * price))
    levels.extend(("Smart Zone", side * center) for direction, _, _, center in zones if direction == side)
    preferred = highs[peak] - settings.depth * span
    choices = []
    # The test and recovery may span two consecutive bars after the peak.
    # Intersect each range separately so a price gap cannot qualify as a test.
    first_test = 19 if v4 and peak < 19 and ctx.time - bars[19].time == 900 else 20
    for label, level in levels:
        if close <= level:
            continue
        lower = max(level - .25 * atr, highs[peak] - .786 * span)
        upper = min(level + .25 * atr, highs[peak] - .236 * span, close - settings.entryOffsetAtr * atr)
        for i in range(first_test, 21):
            bottom = ceil(max(lower, lows[i]) * 100 - 1e-8)
            top = floor(min(upper, highs[i]) * 100 + 1e-8)
            if bottom <= top:
                test = min(top, max(bottom, round(preferred * 100))) / 100
                choices.append((abs(test - preferred), test, label, bottom, top))
    if not choices:
        return None, "no retest in range"
    _, _, label, bottom, top = min(choices)
    # A deep second test can erase the recovery. Bid only for a shallow retrace.
    entry = floor((close - settings.entryOffsetAtr * atr) * 100 + 1e-8) / 100
    stop = min(trough - settings.bufferAtr * atr, entry - settings.minRiskAtr * atr)
    risk = entry - stop
    if min(side * entry, side * stop) <= 0 or risk > settings.maxRiskAtr * atr:
        return None, "stop too far"
    reward = settings.rr * risk
    for direction, low, high, _ in zones:
        near, far = (low, high) if side == 1 else (-high, -low)
        if direction != side and far >= entry:
            reward = min(reward, near - entry - settings.targetBufferAtr * atr)
    barrier = lux_levels.get(side)
    if barrier is not None and side * barrier >= close:
        reward = min(reward, side * barrier - entry - settings.targetBufferAtr * atr)
    if side * (entry + reward) <= 0 or reward - settings.estimatedCost < settings.minRewardRisk * risk:
        return None, "insufficient room"
    state["attempted"] = key
    lo, hi = sorted((side * bottom / 100, side * top / 100))
    detail = f"Confirmed pullback | {label} tested {lo:.2f}–{hi:.2f}"
    return (ctx.time, side, side * entry, side * stop, side * (entry + risk), side * (entry + reward)), detail


def reversal(correction, side, slow, atr, high, low, span):
    return (high - low > .786 * span
            or any(side * (b.open - b.close) > 1.25 * atr for b in correction)
            or any(side * b.close < slow - .25 * atr for b in correction))


def rejection(bar, side, fast, slow, atr, v4):
    recovery = bar.close - bar.low if side == 1 else bar.high - bar.close
    body = side * (bar.close - bar.open)
    if side * bar.close <= fast:
        return False
    if v4:
        # Require directional displacement even if a long wick lifts the close.
        return fast - slow >= .15 * atr and body >= .35 * atr and recovery >= .55 * (bar.high - bar.low)
    return fast - slow >= .25 * atr and body > 0 and recovery >= .6 * (bar.high - bar.low)


def combined_plan(ctx, bar, atr, previous_close):
    state = ctx.state
    levels, lux = update_lux_breaks(ctx, bar, previous_close)
    zones, trend = update_smart_zones(ctx, bar, previous_close, atr)
    broken = new_structure_break(ctx, bar, lux)
    if broken:
        state["broken"] = broken
        state.setdefault("breaks", {})[broken.side] = broken
    # Observe every candidate even while occupied. Demo reconstructs past bars
    # without a portfolio, so position state must not change which leg was seen.
    pending = state.get("candidate")
    occupied = bool(ctx.portfolio.positions or ctx.portfolio.position)
    fill = ctx.portfolio.get("last_limit_fill_signal_time")
    if pending:
        start, side, price = pending[:3]
        if fill == start:
            state["plan"] = state["candidate"] = None
            return None
        reason = None
        if ctx.time >= start + 900 * ctx.parameters.expiryBars:
            reason = "setup expired"
        elif side * ((bar.low if side > 0 else bar.high) - price) <= 0:
            reason = "first retest already occurred"
        elif (trend != side or side * (bar.close - state["smart_slow"]) < 0
              or broken and broken.side != side or side * (bar.open - bar.close) > 1.25 * atr):
            reason = "potential reversal"
        if reason:
            state["candidate"] = None
        if (reason or occupied) and state.pop("plan", None):
            return Signal("cancel", f"Withdraw limit | {reason or 'position open'}")
        return None

    plan, detail = pullback(ctx, bar, atr, trend, zones, levels, lux)
    state["candidate"] = plan
    if plan and not occupied:
        state["plan"] = plan
        return emit(ctx.parameters, plan, detail, None)
    return None


def proposed_order(ctx, setup, bar, atr):
    settings = ctx.parameters
    if setup is None or setup.origin is None or not atr or ctx.portfolio.positions or ctx.portfolio.position:
        return None, ""
    side = setup.side
    entry = setup.extreme + (setup.origin - setup.extreme) * settings.depth
    stop = setup.origin - side * settings.bufferAtr * atr
    risk = side * (entry - stop)
    if (min(entry, stop) <= 0 or not settings.minRiskAtr * atr <= risk <= settings.maxRiskAtr * atr
            or side * (bar.close - entry) <= 0):
        return None, "entry or stop outside bounds"

    reward = risk * settings.rr
    detail = "Price Action " + ("BOS" if setup.continuation else "CHoCH")
    target = entry + side * reward
    if target <= 0:
        return None, "target outside bounds"
    return (setup.time, side, entry, stop, entry + side * risk, target), detail


def on_bar(ctx):
    if ctx.provisional:
        return None
    bar, state, settings = ctx.bars[-1], ctx.state, ctx.parameters
    if settings.minRiskAtr > settings.maxRiskAtr:
        raise ValueError("The minimum ATR risk must be at most the maximum ATR risk")
    atr = update_atr(ctx, bar, state)
    previous_close = ctx.close[-2] if ctx.bars.count > 1 else None
    if settings.combined:
        return combined_plan(ctx, bar, atr, previous_close)

    setup, previous_plan = state.get("setup"), state.get("plan")
    fill_time = ctx.portfolio.get("last_limit_fill_signal_time")
    if setup is not None and fill_time is not None and fill_time >= setup.time:
        setup, previous_plan = None, None
    new_setup = new_structure_break(ctx, bar, None)
    reason = "setup no longer qualifies"
    if new_setup is not None:
        setup, reason = new_setup, "superseded by a new Price Action break"
    elif setup is not None:
        if ctx.bars.count - setup.index >= settings.expiryBars:
            setup, reason = None, "setup expired"
        elif setup.origin is not None and setup.side * (bar.close - setup.origin) < 0:
            setup, reason = None, "close crossed the impulse origin"
        elif setup.side > 0:
            setup.extreme = max(setup.extreme, bar.high)
        else:
            setup.extreme = min(setup.extreme, bar.low)
    state["setup"] = setup
    if "last_limit_fill_signal_time" in ctx.portfolio and not ctx.reporting:
        return None

    plan, detail = proposed_order(ctx, setup, bar, atr)
    state["plan"] = plan
    if plan == previous_plan:
        return None
    if plan is None:
        return Signal("cancel", f"Withdraw limit | {detail or reason}")
    return emit(settings, plan, detail, previous_plan)


def emit(settings, plan, detail, previous_plan):
    setup_time, side, entry, stop, tp1, target = plan
    action = "Revise" if previous_plan and previous_plan[0] == setup_time else "Arm"
    stamp = datetime.fromtimestamp(setup_time, UTC).strftime("%Y-%m-%d %H:%M")
    stamp += " (feed time, bar open)"
    return Signal("buy" if side > 0 else "sell", f"{action} limit | {detail} | setup {stamp}",
                  expires_at=setup_time + 900 * (1 + settings.expiryBars) if settings.combined else None,
                  limit=entry, sl=stop, tp1=tp1, tp=target, breakeven=settings.breakeven, rr=settings.rr)
