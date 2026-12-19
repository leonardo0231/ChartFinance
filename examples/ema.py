META = indicator(
    title="Exponential Moving Average",
    overlay=True,
    parameters={"length": Int(20, min=2, max=500)},
    outputs=("ema",),
)


def on_bar(ctx):
    length = ctx.parameters.length
    if ctx.bars.count < length:
        return None
    if "ema" not in ctx.state:
        ctx.state["ema"] = mean(ctx.close.last(length))
    else:
        previous = ctx.state["ema"]
        ctx.state["ema"] = previous + 2 / (length + 1) * (ctx.close[-1] - previous)
    return Plot("ema", ctx.state["ema"], color="#eeb574")
