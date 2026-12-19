"""Append to the frozen Combined V3 source for the exit experiment."""

_entry_on_bar = on_bar


def invalidation(state, bar, side):
    fast, slow = state["smart_fast"], state["smart_slow"]
    if side * (fast - slow) <= 0 or side * (bar.close - state["smart_trend"]) <= 0:
        return "trend lost"
    if side * (bar.close - slow) < 0:
        return "EMA55 crossed"
    broken = state.get("broken")
    if broken and broken.time == bar.time and broken.side == -side:
        return "opposite break"
    if side * (bar.open - bar.close) > 1.25 * state["atr"]:
        return "adverse body"
    return None


def on_bar(ctx):
    # Keep the entry state machine current, even when it just acknowledged a fill.
    result = _entry_on_bar(ctx)
    if ctx.provisional or not ctx.parameters.combined or not ctx.portfolio.position:
        return result
    side = 1 if ctx.portfolio.position > 0 else -1
    reason = invalidation(ctx.state, ctx.bars[-1], side)
    return Signal("close", reason) if reason else result
