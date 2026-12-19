"""Public ChartFinance script types. The worker injects these names in every script."""

from dataclasses import dataclass
from typing import Any

SDK_VERSION = 1


def Int(default, min=None, max=None):
    return {"type": "integer", "default": default, "min": min, "max": max}


def Float(default, min=None, max=None):
    return {"type": "number", "default": default, "min": min, "max": max}


def Bool(default):
    return {"type": "boolean", "default": default}


def Choice(default, choices):
    return {"type": "choice", "default": default, "choices": list(choices)}


def indicator(title, overlay=True, parameters=None, warmup_bars=0, inputs=("bars",), outputs=(), dependencies=()):
    return {
        "title": title,
        "kind": "indicator",
        "sdk_version": SDK_VERSION,
        "overlay": overlay,
        "parameters": {} if parameters is None else parameters,
        "warmup_bars": warmup_bars,
        "inputs": list(inputs),
        "outputs": list(outputs),
        "dependencies": list(dependencies),
    }


def strategy(title, parameters=None, warmup_bars=0, inputs=("bars",), outputs=(), dependencies=()):
    return {
        **indicator(title, True, parameters, warmup_bars, inputs, outputs, dependencies),
        "kind": "strategy",
    }


@dataclass(frozen=True)
class Plot:
    id: str
    value: float | None
    color: str = "#6c66f4"
    target: str | None = None
    kind: str = "line"
    title: str = ""
    width: int = 2
    visible: bool = True
    price_labels: bool = True
    line_breaks: bool = False


def Histogram(id, value, color="#56b8aa", target=None):
    return Plot(id, value, color, target, "histogram")


def Line(id, value, color="#6c66f4", target=None):
    return Plot(id, value, color, target)


@dataclass(frozen=True)
class Marker:
    id: str
    value: float
    text: str = ""
    color: str = "#d49e59"
    target: str = "overlay"


@dataclass(frozen=True)
class Record:
    event: str
    fields: dict[str, Any]


@dataclass(frozen=True)
class ZoneStats:
    side: str
    touches: int
    samples: int
    scope: str
    horizon: int
    bounce: float | None
    break_: float | None
    unresolved: float | None
    active: bool = True


@dataclass(frozen=True)
class Zone:
    id: str
    start: int
    end: int
    top: float
    bottom: float
    color: str
    text: str
    stats: ZoneStats | None = None


@dataclass(frozen=True)
class Segment:
    id: str
    start: int
    end: int
    first: float
    last: float
    color: str
    text: str
    width: int = 1


@dataclass(frozen=True)
class Shape:
    id: str
    style: str
    location: str
    size: str
    color: str
    text: str


@dataclass(frozen=True)
class Signal:
    side: str
    reason: str = ""
    volume: float | None = None
    sl: float | None = None
    tp: float | None = None
    limit: float | None = None
    tp1: float | None = None
    rr: float | None = None
    breakeven: bool = False
    expires_at: int | None = None


OrderIntent = Signal


@dataclass(frozen=True, slots=True)
class Bar:
    time: int
    open: float
    high: float
    low: float
    close: float
    tick_volume: int = 0
    real_volume: float = 0
    spread_points: int = 0
    is_closed: bool = True
    revision: int = 1


class Series:
    __slots__ = ("_values", "_count")

    def __init__(self, values):
        self._values = values
        self._count = len(values)

    @property
    def count(self):
        return self._count

    def __len__(self):
        return self._count

    def __getitem__(self, index):
        selected = range(self._count)[index]
        if isinstance(selected, range):
            return tuple(self._values[index] for index in selected)
        return self._values[selected]

    def __iter__(self):
        return (self._values[index] for index in range(self._count))

    def last(self, count=1):
        if type(count) is not int or count < 0:
            raise ValueError("Series.last expects a nonnegative integer")
        return self[max(0, len(self) - count):]


class Values(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


@dataclass(frozen=True, slots=True)
class Context:
    time: int
    bars: Series
    open: Series
    high: Series
    low: Series
    close: Series
    volume: Series
    parameters: Values
    portfolio: Values
    state: dict[str, Any]
    tick: Values | None = None
    provisional: bool = False
    market: Values | None = None
    reporting: bool = True


def mean(values):
    return sum(values) / len(values)


GLOBALS = {
    "Int": Int, "Float": Float, "Bool": Bool, "Choice": Choice,
    "indicator": indicator, "strategy": strategy, "Plot": Plot,
    "Line": Line, "Histogram": Histogram, "Marker": Marker, "Record": Record,
    "Signal": Signal, "OrderIntent": OrderIntent, "mean": mean,
    "Zone": Zone, "ZoneStats": ZoneStats, "Segment": Segment, "Shape": Shape,
}
