META = strategy(
    title="EMA Crossover",
    parameters={"fast": Int(9, min=2, max=60), "slow": Int(21, min=3, max=120)},
    warmup_bars=120,
    outputs=("fast_ema", "slow_ema"),
)


def update_ema(ctx, key, period):
    if ctx.bars.count < period:
        return None
    if key not in ctx.state:
        ctx.state[key] = mean(ctx.close.last(period))
    else:
        previous = ctx.state[key]
        ctx.state[key] = previous + 2 / (period + 1) * (ctx.close[-1] - previous)
    return ctx.state[key]


def on_bar(ctx):
    if ctx.parameters.fast >= ctx.parameters.slow:
        raise ValueError("The fast period must be shorter than the slow period")
    fast = update_ema(ctx, "fast", ctx.parameters.fast)
    slow = update_ema(ctx, "slow", ctx.parameters.slow)
    if fast is None or slow is None:
        return None
    plots = [
        Plot("fast_ema", fast, color="#818cf8"),
        Plot("slow_ema", slow, color="#eeb574"),
    ]
    difference = fast - slow
    previous = ctx.state.get("difference")
    ctx.state["difference"] = difference
    if ctx.provisional or previous is None:
        return plots
    if previous <= 0 < difference:
        return [*plots, Signal("buy", "Fast EMA crossed above slow EMA")]
    if previous >= 0 > difference:
        return [*plots, Signal("sell", "Fast EMA crossed below slow EMA")]
    return plots
