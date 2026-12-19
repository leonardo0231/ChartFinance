"""Closed-bar XAUUSD M15 limit plans for alerts and ordered-tick research."""

from datetime import UTC, datetime
from math import ceil, floor

META = {
    **strategy(
        title="XAUUSD M15 Price Action Confluence",
        warmup_bars=600,
        parameters={
            "combined": {**Bool(True), "title": "Require trend and a confirmed retest zone"},
            "strength": {**Int(3, min=1, max=30), "title": "Price Action pivot confirmation bars"},
            "depth": {**Float(0.705, min=0.3, max=0.9), "title": "Preferred retracement"},
            "rr": {**Float(3.0, min=1.0, max=10.0), "title": "Final target (R multiple)"},
            "bufferAtr": {**Float(0.2, min=0.0, max=3.0), "title": "Stop buffer beyond leg origin (ATR)"},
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


def retest_entry(setup, atr, zones, preferred):
    # A confirmed resistance break can act as support and vice versa.
    lo, hi = sorted(setup.extreme + (setup.origin - setup.extreme) * depth for depth in (0.618, 0.786))
    width = 0.15 * atr
    candidates = [("Swing retest", setup.broken - width, setup.broken + width)]
    if setup.lux_break is not None:
        candidates.extend((f"LuxAlgo {setup.lux_break:.2f} | Smart Zone", bottom, top)
                          for direction, bottom, top, _ in zones if direction == setup.side)
    matches = []
    for label, bottom, top in candidates:
        # Round inward so a cent-aligned XAUUSD price is inside both intervals.
        lower = ceil(max(lo, bottom) * 100 - 1e-8)
        upper = floor(min(hi, top) * 100 + 1e-8)
        if lower <= upper:
            price = min(upper, max(lower, round(preferred * 100))) / 100
            matches.append((abs(price - preferred), price, f"{label} {lower/100:.2f}–{upper/100:.2f}"))
    return min(matches) if matches else None


def proposed_order(ctx, setup, bar, atr, zones, smart_trend, lux_levels):
    settings = ctx.parameters
    if setup is None or setup.origin is None or not atr or ctx.portfolio.positions or ctx.portfolio.position:
        return None, ""
    side = setup.side
    entry = setup.extreme + (setup.origin - setup.extreme) * settings.depth
    if settings.combined:
        if not setup.continuation or smart_trend != side:
            return None, "trend-aligned continuation required"
        match = retest_entry(setup, atr, zones, entry)
        if not match:
            return None, "no confirmed zone overlaps the retracement"
        _, entry, location = match
    stop = setup.origin - side * settings.bufferAtr * atr
    risk = side * (entry - stop)
    if (min(entry, stop) <= 0 or not settings.minRiskAtr * atr <= risk <= settings.maxRiskAtr * atr
            or side * (bar.close - entry) <= 0):
        return None, "entry or stop outside bounds"

    reward = risk * settings.rr
    detail = "Price Action " + ("BOS" if setup.continuation else "CHoCH")
    if settings.combined:
        obstacles = []
        for zone_side, bottom, top, _ in zones:
            if zone_side != side:
                near, far = (bottom, top) if side > 0 else (top, bottom)
                if side * (far - entry) >= 0:
                    obstacles.append(max(0.0, side * (near - entry)))
        lux_level = lux_levels.get(side)
        if lux_level is not None and lux_level != setup.lux_break and side * (lux_level - entry) >= 0:
            obstacles.append(side * (lux_level - entry))
        if obstacles:
            reward = min(reward, min(obstacles) - settings.targetBufferAtr * atr)
        if reward - settings.estimatedCost < settings.minRewardRisk * risk:
            return None, "insufficient room to opposing level"
        detail += f" | {location}"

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
    zones, smart_trend, lux_levels, latest_lux_break = (), 0, {}, None
    if settings.combined:
        lux_levels, latest_lux_break = update_lux_breaks(ctx, bar, previous_close)
        zones, smart_trend = update_smart_zones(ctx, bar, previous_close, atr)

    setup, previous_plan = state.get("setup"), state.get("plan")
    fill_time = ctx.portfolio.get("last_limit_fill_signal_time")
    if setup is not None and fill_time is not None and fill_time >= setup.time:
        setup, previous_plan = None, None
    new_setup = new_structure_break(ctx, bar, latest_lux_break)
    reason = "setup no longer qualifies"
    if new_setup is not None:
        setup, reason = new_setup, "superseded by a new Price Action break"
    elif setup is not None:
        if (ctx.bars.count - setup.index >= settings.expiryBars
                or settings.combined and ctx.time >= setup.time + 900 * settings.expiryBars):
            setup, reason = None, "setup expired"
        elif settings.combined and previous_plan and setup.side * (
                (bar.low if setup.side == 1 else bar.high) - previous_plan[2]) <= 0:
            setup, reason = None, "first retest already occurred"
        elif settings.combined and (smart_trend != setup.side or ctx.portfolio.positions or ctx.portfolio.position):
            setup, reason = None, "trend invalidated or position open"
        elif setup.origin is not None and setup.side * (bar.close - setup.origin) < 0:
            setup, reason = None, "close crossed the impulse origin"
        elif settings.combined:
            # Never chase an extension, re-arm a missed touch or revise risk retrospectively.
            return None
        elif setup.side > 0:
            setup.extreme = max(setup.extreme, bar.high)
        else:
            setup.extreme = min(setup.extreme, bar.low)
    state["setup"] = setup
    if "last_limit_fill_signal_time" in ctx.portfolio and not ctx.reporting:
        return None

    plan, detail = proposed_order(ctx, setup, bar, atr, zones, smart_trend, lux_levels)
    if settings.combined and plan is None:
        state["setup"] = None
    state["plan"] = plan
    if plan == previous_plan:
        return None
    if plan is None:
        return Signal("cancel", f"Withdraw limit | {detail or reason}")
    setup_time, side, entry, stop, tp1, target = plan
    action = "Revise" if previous_plan and previous_plan[0] == setup_time else "Arm"
    stamp = datetime.fromtimestamp(setup_time, UTC).strftime("%Y-%m-%d %H:%M UTC")
    return Signal("buy" if side > 0 else "sell", f"{action} limit | {detail} | setup {stamp}",
                  expires_at=setup_time + 900 * (1 + settings.expiryBars) if settings.combined else None,
                  limit=entry, sl=stop, tp1=tp1, tp=target, breakeven=settings.breakeven, rr=settings.rr)
