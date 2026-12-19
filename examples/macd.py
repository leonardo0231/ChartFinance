META = indicator(
    title="MACD",
    overlay=False,
    parameters={
        "fast": Int(12, min=2, max=100),
        "slow": Int(26, min=3, max=200),
        "signal": Int(9, min=2, max=80),
    },
    outputs=("macd", "signal", "difference"),
)


def update_ema(ctx, key, length):
    if ctx.bars.count < length:
        return None
    if key not in ctx.state:
        ctx.state[key] = mean(ctx.close.last(length))
    else:
        previous = ctx.state[key]
        ctx.state[key] = previous + 2 / (length + 1) * (ctx.close[-1] - previous)
    return ctx.state[key]


def on_bar(ctx):
    if ctx.parameters.fast >= ctx.parameters.slow:
        raise ValueError("The fast period must be shorter than the slow period")
    fast = update_ema(ctx, "fast", ctx.parameters.fast)
    slow = update_ema(ctx, "slow", ctx.parameters.slow)
    if fast is None or slow is None:
        return None
    value = fast - slow
    length = ctx.parameters.signal
    window = ctx.state.setdefault("seed", [])
    if "signal" not in ctx.state:
        window.append(value)
        if len(window) < length:
            return Plot("macd", value, color="#818cf8")
        ctx.state["signal"] = mean(window)
    else:
        previous = ctx.state["signal"]
        ctx.state["signal"] = previous + 2 / (length + 1) * (value - previous)
    signal = ctx.state["signal"]
    return [
        Plot("macd", value, color="#818cf8"),
        Plot("signal", signal, color="#eeb574"),
        Histogram("difference", value - signal, color="#52ae93"),
    ]
