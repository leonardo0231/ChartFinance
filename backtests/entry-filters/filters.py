"""Construct closed-bar, single-veto research variants of the bundled V3."""

FILTERS = ("efficiency", "alignment", "shock", "stretch", "activity", "room")


def variant(source, name):
    if name == "current":
        return source
    if name not in FILTERS:
        raise ValueError(name)
    return source + "\nFILTER_NAME = " + repr(name) + "\n" + OVERLAY


OVERLAY = '''
from statistics import median
_original_pullback = pullback


def filter_value(ctx, bar, atr, side, plan):
    state = ctx.state
    if FILTER_NAME == "efficiency":
        closes = ctx.close.last(13)
        travel = sum(abs(y-x) for x, y in zip(closes, closes[1:]))
        value = abs(closes[-1]-closes[0])/travel if travel else 0.
        return value, value < .20
    if FILTER_NAME == "alignment":
        value = side*(state["smart_slow"]-state["smart_trend"])
        return value, value <= 0
    if FILTER_NAME == "shock":
        previous = ctx.close[-2]
        tr = max(bar.high, previous) - min(bar.low, previous)
        prior_atr = (14*atr-tr)/13
        return tr/prior_atr if prior_atr > 0 else None, tr > 2*prior_atr
    if FILTER_NAME == "stretch":
        value = side*(bar.close-state["smart_fast"])/atr
        return value, value > 1.5
    if FILTER_NAME == "activity":
        typical = median(b.tick_volume for b in ctx.bars.last(21)[:-1])
        return bar.tick_volume/typical if typical else None, bar.tick_volume < .5*typical
    _, _, entry, stop, _, target = plan
    value = (side*(target-entry)-ctx.parameters.estimatedCost)/(side*(entry-stop))
    return value, value < 2


def pullback(ctx, bar, atr, side, zones, lux_levels, latest_lux_break):
    plan, detail = _original_pullback(ctx, bar, atr, side, zones, lux_levels, latest_lux_break)
    if plan is None:
        return plan, detail
    # The qualifying impulse was consumed, but no phantom order may remain on veto.
    value, veto = filter_value(ctx, bar, atr, side, plan)
    ctx.state["filter_check"] = (ctx.time, side, plan[2], value, veto,
                                 bool(ctx.portfolio.position or ctx.portfolio.positions))
    if veto:
        return None, FILTER_NAME
    return plan, detail
'''
