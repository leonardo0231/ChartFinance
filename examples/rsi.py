META = indicator(
    title="Relative Strength Index",
    overlay=False,
    parameters={"length": Int(14, min=2, max=500)},
    outputs=("rsi",),
)


def on_bar(ctx):
    length = ctx.parameters.length
    if ctx.bars.count <= length:
        return None
    if "gain" not in ctx.state:
        window = ctx.close.last(length + 1)
        changes = [new - old for old, new in zip(window, window[1:])]
        gain = mean([max(0, change) for change in changes])
        loss = mean([max(0, -change) for change in changes])
    else:
        change = ctx.close[-1] - ctx.close[-2]
        gain = (ctx.state["gain"] * (length - 1) + max(0, change)) / length
        loss = (ctx.state["loss"] * (length - 1) + max(0, -change)) / length
    ctx.state.update(gain=gain, loss=loss)
    if not loss:
        value = 100 if gain else 50
    else:
        value = 100 - 100 / (1 + gain / loss)
    return Plot("rsi", value, color="#be94ff")
