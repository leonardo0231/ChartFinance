import ast
from importlib.metadata import PackageNotFoundError, version
import math
from numbers import Real
import re
import traceback

from . import sdk

SOURCE_FILE = "<ChartFinance script>"
MAX_OUTPUTS_PER_EVENT = 32
MAX_PLOT_POINTS = 120_000
MAX_RECORDS = 60_000
MAX_INPUT_BYTES = 48 * 1024 * 1024
MAX_OUTPUT_BYTES = 32 * 1024 * 1024
PINNED_LIBRARIES = {"numpy"}


def diagnostics(exc):
    frame = next(
        (item for item in reversed(traceback.extract_tb(exc.__traceback__))
         if item.filename == SOURCE_FILE),
        None,
    )
    if isinstance(exc, SyntaxError):
        line, column = exc.lineno or 1, exc.offset or 1
    else:
        line, column = (frame.lineno, (frame.colno or 0) + 1) if frame else (1, 1)
    return [{
        "line": max(1, line),
        "column": max(1, column),
        "severity": "error",
        "message": f"{type(exc).__name__}: {str(exc)[:500]}",
    }]


def finite(value):
    try:
        return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def param_value(spec, value):
    match spec["type"]:
        case "integer":
            valid = type(value) is int and finite(value)
        case "number":
            valid = finite(value)
        case "boolean":
            return type(value) is bool
        case "choice":
            return isinstance(value, str) and value in spec["choices"]
        case _:
            return False
    return valid and (spec.get("min") is None or value >= spec["min"]) and (
        spec.get("max") is None or value <= spec["max"]
    )


def checked_manifest(meta, expected_kind=None, imported=()):
    if not isinstance(meta, dict):
        raise ValueError("Define META with indicator(...) or strategy(...)")
    kind = meta.get("kind")
    if kind not in ("indicator", "strategy") or (expected_kind and kind != expected_kind):
        raise ValueError(f"Expected a {expected_kind or 'script'} manifest")
    title = meta.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 100:
        raise ValueError("Manifest title must be 1 to 100 characters")
    if meta.get("sdk_version") != sdk.SDK_VERSION:
        raise ValueError(f"Unsupported SDK version. Use SDK {sdk.SDK_VERSION}")
    warmup = meta.get("warmup_bars", 0)
    if type(warmup) is not int or not 0 <= warmup <= 5000:
        raise ValueError("warmup_bars must be an integer from 0 to 5000")
    specs = meta.get("parameters", {})
    if not isinstance(specs, dict) or len(specs) > 24:
        raise ValueError("Manifest parameters must be a mapping with up to 24 entries")
    parameters = {}
    for name, incoming in specs.items():
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,39}", name):
            raise ValueError("Invalid parameter name")
        if not isinstance(incoming, dict) or "default" not in incoming or "type" not in incoming:
            raise ValueError(f"Parameter {name} needs a type and default")
        spec = {key: incoming[key] for key in ("default", "type", "min", "max", "choices", "title")
                if key in incoming}
        if spec["type"] == "choice" and (
            not isinstance(spec.get("choices"), list)
            or len(spec["choices"]) > 30
            or any(not isinstance(x, str) or len(x) > 100 for x in spec["choices"])
        ):
            raise ValueError(f"Invalid choices for {name}")
        if any(spec.get(k) is not None and not finite(spec[k]) for k in ("min", "max")):
            raise ValueError(f"Invalid numeric bound for {name}")
        if not param_value(spec, spec["default"]):
            raise ValueError(f"Invalid default for {name}")
        if "title" in spec and (not isinstance(spec["title"], str) or len(spec["title"]) > 100):
            raise ValueError(f"Invalid title for parameter {name}")
        parameters[name] = spec

    declarations = {}
    for key, default in (("inputs", ["bars"]), ("outputs", [])):
        values = meta.get(key, default)
        if (not isinstance(values, (tuple, list)) or len(values) > 24
                or any(not isinstance(item, str) or len(item) > 100 for item in values)):
            raise ValueError(f"Manifest {key} must list up to 24 names")
        declarations[key] = list(values)
    requested = meta.get("dependencies", [])
    if (not isinstance(requested, (tuple, list)) or
            any(not isinstance(name, str) or name not in PINNED_LIBRARIES for name in requested)):
        raise ValueError("Declare dependencies that are bundled and pinned, such as NumPy ('numpy')")
    try:
        dependencies = {library: version(library) for library in sorted(set(requested) | set(imported))}
    except PackageNotFoundError as exc:
        raise ValueError(f"Script dependency {exc.name} is unavailable in the calculation environment") from exc
    execution = {}
    if "tick_only" in meta:
        if kind != "strategy" or type(meta["tick_only"]) is not bool:
            raise ValueError("tick_only must be a boolean on a strategy")
        execution["tick_only"] = meta["tick_only"]
    if "deployment" in meta:
        deployment = meta["deployment"]
        if (kind != "strategy" or not isinstance(deployment, dict)
                or set(deployment) != {"policy", "symbol", "timeframe", "parameters"}
                or deployment["policy"] != "alert"
                or not all(isinstance(deployment[key], str) and 0 < len(deployment[key]) <= 32
                           for key in ("symbol", "timeframe"))
                or not isinstance(deployment["parameters"], dict)
                or any(key not in parameters or not param_value(parameters[key], value)
                       for key, value in deployment["parameters"].items())):
            raise ValueError("Declare an alert deployment with its symbol, timeframe and required parameters")
        execution["deployment"] = deployment
    return {
        "title": title,
        "kind": kind,
        "sdk_version": sdk.SDK_VERSION,
        "overlay": bool(meta.get("overlay", True)),
        "warmup_bars": warmup,
        "parameters": parameters,
        "dependencies": dependencies,
        **declarations,
        **execution,
    }


class Program:
    def __init__(self, source, expected_kind=None, parameters=None, *, market=None):
        scope = {"__name__": "__chartfinance_script__", **sdk.GLOBALS}
        tree = ast.parse(source, SOURCE_FILE, mode="exec")
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.partition(".")[0])
        exec(compile(tree, SOURCE_FILE, "exec"), scope)
        self.manifest = checked_manifest(scope.get("META"), expected_kind, imported & PINNED_LIBRARIES)
        self.on_bar = scope.get("on_bar")
        self.on_tick = scope.get("on_tick")
        if not callable(self.on_bar) and not callable(self.on_tick):
            raise ValueError("Define on_bar(ctx) or on_tick(ctx)")
        if self.on_bar is not None and not callable(self.on_bar):
            raise ValueError("on_bar must be a function")
        if self.on_tick is not None and not callable(self.on_tick):
            raise ValueError("on_tick must be a function")
        self.manifest["events"] = [name for name in ("on_bar", "on_tick") if getattr(self, name)]
        specs = self.manifest["parameters"]
        supplied = parameters if parameters is not None else {}
        if not isinstance(supplied, dict) or set(supplied) - set(specs):
            raise ValueError("Parameters contain fields absent from the manifest")
        self.parameters = sdk.Values()
        for name, spec in specs.items():
            value = supplied.get(name, spec["default"])
            if not param_value(spec, value):
                raise ValueError(f"Invalid value for parameter {name}")
            self.parameters[name] = value
        self.state = {}
        self.market = None if market is None else sdk.Values(market)
        self.series = {key: [] for key in ("bars", "open", "high", "low", "close", "volume")}
        self.plots = {}
        self.markers = []
        self.visuals = []
        self.records = []
        self.plot_points = 0

    def bar(self, incoming, portfolio, capture=True):
        bar = sdk.Bar(**{field: incoming[field] for field in sdk.Bar.__dataclass_fields__
                         if field in incoming})
        if self.series["bars"] and bar.time <= self.series["bars"][-1].time:
            raise ValueError("Bars must have unique timestamps and be in ascending UTC order")
        for key in ("open", "high", "low", "close"):
            self.series[key].append(getattr(bar, key))
        self.series["bars"].append(bar)
        self.series["volume"].append(bar.tick_volume)
        return self._step(self.on_bar, bar.time, portfolio, capture, provisional=not bar.is_closed)

    def tick(self, tick, portfolio, capture=True):
        return self._step(self.on_tick, tick["time_msc"] // 1000, portfolio, capture, tick=tick)

    def _step(self, callback, time, portfolio, capture, provisional=False, tick=None):
        if callback is None:
            return []
        account = {"cash": None, "equity": None, "position": 0, "entry_price": None,
                   "positions": [], **portfolio}
        if "position" not in portfolio and account["positions"]:
            account["position"] = sum(
                row.get("lots", 0) * (1 if row.get("side") == "buy" else -1)
                for row in account["positions"]
            )
            if len(account["positions"]) == 1:
                account["entry_price"] = account["positions"][0].get("price_open")
        ctx = sdk.Context(
            time=time,
            **{key: sdk.Series(values) for key, values in self.series.items()},
            parameters=sdk.Values(self.parameters),
            portfolio=sdk.Values(account),
            state=self.state,
            provisional=provisional,
            tick=sdk.Values(tick) if tick is not None else None,
            market=self.market,
            reporting=capture,
        )
        outputs = callback(ctx)
        if not capture or outputs is None:
            return []
        if not isinstance(outputs, (list, tuple)):
            outputs = [outputs]
        if len(outputs) > MAX_OUTPUTS_PER_EVENT:
            raise ValueError(f"Return up to {MAX_OUTPUTS_PER_EVENT} outputs per event")
        signals = []
        for output in outputs:
            if isinstance(output, sdk.Plot):
                self._plot(output, time)
            elif isinstance(output, sdk.Marker):
                if finite(output.value):
                    self._count_plot_point()
                    self.markers.append({
                        "id": str(output.id)[:80], "time": time, "value": float(output.value),
                        "text": str(output.text)[:160], "color": str(output.color)[:40],
                        "target": str(output.target)[:80],
                    })
            elif isinstance(output, (sdk.Zone, sdk.Segment, sdk.Shape)):
                self._visual(output, time)
            elif isinstance(output, sdk.Record):
                self._record(output, time)
            elif isinstance(output, sdk.Signal):
                signal = self._signal(output, time, provisional)
                if tick is not None:
                    signal["time_msc"] = tick["time_msc"]
                    signal["sequence"] = tick.get("sequence", 0)
                signals.append(signal)
            elif output is not None:
                raise ValueError("Return a Plot, Marker, Zone, Segment, Shape, Record, Signal or None")
        return signals

    def _record(self, output, time):
        if len(self.records) >= MAX_RECORDS:
            raise ValueError(f"Output exceeds {MAX_RECORDS} research records")
        fields = output.fields
        if (not isinstance(output.event, str) or not 1 <= len(output.event) <= 80
                or not isinstance(fields, dict) or len(fields) > 48
                or any(not isinstance(key, str) or not 1 <= len(key) <= 80 for key in fields)
                or any(value is not None and not (
                    type(value) is bool or finite(value) and type(value) in (int, float)
                    or isinstance(value, str) and len(value) <= 500
                ) for value in fields.values())):
            raise ValueError("Research records need named, finite JSON scalar fields")
        self.records.append({"time": time, "event": output.event, "fields": fields.copy()})

    def _visual(self, output, time):
        fields = {"id": str(output.id)[:80], "time": time,
                  "color": str(output.color)[:40], "text": str(output.text)[:160]}
        if isinstance(output, sdk.Shape):
            if output.style not in ("triangleup", "triangledown", "diamond", "xcross", "circle") or (
                output.location not in ("abovebar", "belowbar") or output.size not in ("tiny", "small")
            ):
                raise ValueError("Unsupported shape style, location or size")
            fields.update(kind="shape", style=output.style, location=output.location, size=output.size)
        else:
            if (type(output.start) is not int or type(output.end) is not int
                    or not 0 <= output.start <= output.end <= time):
                raise ValueError("Visual endpoints must be increasing UTC seconds at or before this bar")
            fields.update(start=output.start, end=output.end)
            if isinstance(output, sdk.Zone):
                if not all(finite(p) for p in (output.top, output.bottom)):
                    return
                fields.update(kind="zone", top=float(output.top), bottom=float(output.bottom))
                if output.stats is not None:
                    fields["stats"] = self._zone_stats(output.stats)
            else:
                if not all(finite(p) for p in (output.first, output.last)):
                    return
                fields.update(kind="segment", first=float(output.first), last=float(output.last),
                              width=self._line_width(output.width))
        self._count_plot_point()
        self.visuals.append(fields)

    @staticmethod
    def _zone_stats(stats):
        if (not isinstance(stats, sdk.ZoneStats) or stats.side not in ("support", "resistance")
                or stats.scope not in ("zone", "side") or type(stats.active) is not bool
                or any(type(value) is not int or value < 0 for value in (stats.touches, stats.samples))
                or type(stats.horizon) is not int or stats.horizon < 1):
            raise ValueError("Invalid scored zone metadata")
        values = (stats.bounce, stats.break_, stats.unresolved)
        if not all(value is None for value in values) and not (
                all(finite(value) and 0 <= value <= 1 for value in values)
                and math.isclose(sum(values), 1, abs_tol=1e-9)):
            raise ValueError("Zone probabilities must be all unavailable or sum to one")
        return {"side": stats.side, "touches": stats.touches, "samples": stats.samples,
                "scope": stats.scope, "horizon": stats.horizon, "bounce": stats.bounce,
                "break": stats.break_, "unresolved": stats.unresolved, "active": stats.active}

    @staticmethod
    def _line_width(width):
        if type(width) is not int or not 1 <= width <= 4:
            raise ValueError("Line width must be an integer from 1 to 4")
        return width

    def _count_plot_point(self):
        self.plot_points += 1
        if self.plot_points > MAX_PLOT_POINTS:
            raise ValueError(f"Output exceeds {MAX_PLOT_POINTS} plot points")

    def _plot(self, output, time):
        key = output.id
        if not isinstance(key, str) or not key.strip() or len(key) > 80:
            raise ValueError("Plot id must be a name from 1 to 80 characters")
        target = output.target or ("overlay" if self.manifest["overlay"] else "pane")
        if target not in ("overlay", "pane") or output.kind not in ("line", "histogram", "area"):
            raise ValueError("Unsupported plot target or kind")
        if key not in self.plots and len(self.plots) >= 16:
            raise ValueError("A script may return up to 16 distinct plots")
        plot = self.plots.setdefault(key, {
            "id": key, "target": target, "color": str(output.color)[:40],
            "kind": output.kind, "points": [], "title": str(output.title)[:100],
            "width": self._line_width(output.width), "visible": bool(output.visible),
            "price_labels": bool(output.price_labels),
            "line_breaks": bool(output.line_breaks),
        })
        point = {"time": time, "value": float(output.value) if finite(output.value) else None}
        if plot["points"] and plot["points"][-1]["time"] == time:
            plot["points"][-1] = point
        else:
            self._count_plot_point()
            plot["points"].append(point)

    @staticmethod
    def _signal(output, time, provisional):
        side = output.side.lower() if isinstance(output.side, str) else None
        if side not in ("buy", "sell", "close", "cancel"):
            raise ValueError("Signal side must be buy, sell, close, or cancel")
        values = {"volume": output.volume, "sl": output.sl, "tp": output.tp, "limit": output.limit,
                  "tp1": output.tp1, "rr": output.rr}
        if any(value is not None and (not finite(value) or value <= 0) for value in values.values()):
            raise ValueError("Signal volume, prices and reward multiple must be positive finite values")
        if type(output.breakeven) is not bool:
            raise ValueError("Signal breakeven must be a boolean")
        if output.expires_at is not None and (output.limit is None or type(output.expires_at) is not int
                                               or not time < output.expires_at < 4_102_444_800):
            raise ValueError("Only a limit order may specify a future expiration in seconds")
        if output.limit is not None:
            direction = 1 if side == "buy" else -1
            if (side not in ("buy", "sell") or output.sl is None or output.tp is None
                    or direction * (output.limit - output.sl) <= 0 or direction * (output.tp - output.limit) <= 0
                    or (output.tp1 is not None and (direction * (output.tp1 - output.limit) <= 0
                                                  or direction * (output.tp - output.tp1) < 0))
                    or (output.rr is not None and output.rr < 1)
                    or (output.breakeven and output.tp1 is None)):
                raise ValueError("Limit signals require a directional entry, stop and ordered targets")
        elif (output.tp1 is not None or output.rr is not None or output.breakeven
              or side == "cancel" and any(value is not None for value in values.values())):
            raise ValueError("Limit management fields require a limit entry")
        return {
            "time": time, "side": side, "reason": str(output.reason)[:240],
            "provisional": provisional,
            **{key: float(value) for key, value in values.items() if value is not None},
            **({"breakeven": output.breakeven} if output.limit is not None else {}),
            **({"expires_at": output.expires_at} if output.expires_at is not None else {}),
        }
