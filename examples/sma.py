META = indicator(
    title="Simple Moving Average",
    overlay=True,
    parameters={"length": Int(20, min=2, max=500)},
    outputs=("sma",),
)


def on_bar(ctx):
    length = ctx.parameters.length
    if ctx.bars.count < length:
        return None
    return Plot("sma", mean(ctx.close.last(length)), color="#818cf8")
