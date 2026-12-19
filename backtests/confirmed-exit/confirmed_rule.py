"""Experimental overlay appended to the current strategy in historical replays."""
_entry = on_bar


def review_position(state, bar, side, fill_key, net):
    slow = state["smart_slow"]
    through = side * (bar.close - slow) < 0
    weak = (through or side * (state["smart_fast"] - slow) <= 0
            or side * (bar.close - state["smart_trend"]) <= 0
            or side * (bar.open - bar.close) > 1.25 * state["atr"])
    prior = state.get("exit_observation")
    state["exit_observation"] = (fill_key, side, bar.time, weak, through)
    segment = "profit" if net > 0 else "nonprofit"
    opposing = state.get("breaks", {}).get(-side)
    if opposing and opposing.time == bar.time:
        return segment + " | opposing break"
    if prior and prior[:3] == (fill_key, side, bar.time - 900):
        if net > 0 and through and prior[4]:
            return "profit | two EMA55 closes"
        if net <= 0 and weak and prior[3]:
            return "nonprofit | two weak closes"
    return None


def on_bar(ctx):
    result = _entry(ctx)
    if ctx.provisional or not ctx.parameters.combined:
        return result
    if not ctx.portfolio.position:
        ctx.state.pop("exit_observation", None)
        return result
    side = 1 if ctx.portfolio.position > 0 else -1
    reason = review_position(ctx.state, ctx.bars[-1], side, ctx.portfolio.last_limit_fill_signal_time,
                             ctx.portfolio.liquidation_pnl)
    return Signal("close", reason) if reason else result
