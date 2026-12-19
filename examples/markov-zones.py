"""Estimate how confirmed support and resistance zones react on the chart timeframe."""

from collections import deque
from dataclasses import dataclass, field, replace
from math import isfinite


META = indicator(
    title="Markov Support & Resistance",
    warmup_bars=900,
    inputs=("bars", "market"),
    parameters={
        "pivot_strength": {**Int(3, min=1, max=12), "title": "Pivot confirmation bars"},
        "zone_atr": {**Float(0.30, min=0.05, max=2.0), "title": "Zone half-width (ATR)"},
        "bounce_atr": {**Float(0.60, min=0.05, max=5.0), "title": "Bounce distance (ATR)"},
        "break_atr": {**Float(0.15, min=0.01, max=3.0), "title": "Break buffer (ATR)"},
        "horizon": {**Int(6, min=1, max=24), "title": "Outcome horizon (bars)"},
        "min_samples": {**Int(8, min=1, max=100), "title": "Minimum historical samples"},
        "lifetime": {**Int(350, min=20, max=1500), "title": "Zone lifetime (bars)"},
        "zones_per_side": {**Int(2, min=1, max=3), "title": "Visible zones per side"},
    },
    outputs=("support_resistance_zones",),
)

SUPPORT, RESISTANCE = 1, -1
PRESSURE, INSIDE, REBOUND, BOUNCE, BREAK = range(5)
ATR_LENGTH = 14
TRAINING_WINDOW = 200
MAX_BANDS_PER_SIDE = 24
COLORS = {SUPPORT: "#48c9a92b", RESISTANCE: "#f178892b"}


class TransitionModel:
    def __init__(self):
        self.encounters = deque()
        self.counts = [[0] * 5 for _ in range(3)]
        self.cached = None

    def add(self, transitions):
        self.encounters.append(transitions)
        for start, end in transitions:
            self.counts[start][end] += 1
        if len(self.encounters) > TRAINING_WINDOW:
            for start, end in self.encounters.popleft():
                self.counts[start][end] -= 1
        self.cached = None

    def probabilities(self, horizon):
        if self.cached and self.cached[0] == horizon:
            return self.cached[1]
        rows = []
        for state, counts in enumerate(self.counts):
            total = sum(counts)
            rows.append([count / total for count in counts] if total else
                        [float(state == end) for end in range(5)])
        mass = [0.0, 1.0, 0.0, 0.0, 0.0]
        for _ in range(horizon):
            next_mass = [0.0, 0.0, 0.0, mass[BOUNCE], mass[BREAK]]
            for state, row in enumerate(rows):
                for end, probability in enumerate(row):
                    next_mass[end] += mass[state] * probability
            mass = next_mass
        total = sum(mass)
        result = (mass[BOUNCE] / total, mass[BREAK] / total, sum(mass[:3]) / total)
        self.cached = (horizon, result)
        return result


@dataclass
class Band:
    id: str
    side: int
    center: float
    half_width: float
    atr: float
    latest_pivot: int
    start: int | None = None
    touches: int = 0
    path: list = field(default_factory=list)
    model: TransitionModel = field(default_factory=TransitionModel)

    @property
    def lower(self):
        return self.center - self.half_width

    @property
    def upper(self):
        return self.center + self.half_width

    def state_at(self, close, settings):
        distance = self.side * (close - self.center)
        if distance >= self.half_width + settings.bounce_atr * self.atr:
            return BOUNCE
        if distance <= -self.half_width - settings.break_atr * self.atr:
            return BREAK
        if distance > self.half_width:
            return REBOUND
        if distance < -self.half_width:
            return PRESSURE
        return INSIDE

    def fresh_touch(self, bar, previous_close):
        return (self.side * (previous_close - self.center) > self.half_width
                and bar.low <= self.upper and bar.high >= self.lower)


class Study:
    def __init__(self, settings, tick):
        self.settings = settings
        self.tick = tick
        self.index = -1
        self.previous_close = None
        self.bars = deque(maxlen=2 * settings.pivot_strength + 1)
        self.ranges = deque(maxlen=ATR_LENGTH)
        self.bands = {SUPPORT: [], RESISTANCE: []}
        self.pool = {SUPPORT: TransitionModel(), RESISTANCE: TransitionModel()}
        self.published = {}

    def finish_encounter(self, band):
        transitions = tuple(band.path)
        band.path.clear()
        band.touches += 1
        band.model.add(transitions)
        self.pool[band.side].add(transitions)

    def update_bands(self, side, bar):
        living = []
        for band in self.bands[side]:
            fresh = self.index - band.latest_pivot < self.settings.lifetime
            state = band.state_at(bar.close, self.settings)
            if band.start is not None and (band.path or (fresh and band.fresh_touch(bar, self.previous_close))):
                prior = band.path[-1][1] if band.path else INSIDE
                band.path.append((prior, state))
                if state in (BOUNCE, BREAK) or len(band.path) == self.settings.horizon:
                    self.finish_encounter(band)
            if state != BREAK and (fresh or band.path):
                living.append(band)
        self.bands[side] = living

    def add_pivot(self, side, price, atr, bar):
        bands = self.bands[side]
        matches = [band for band in bands if band.lower <= price <= band.upper]
        if matches:
            band = min(matches, key=lambda item: (abs(item.center - price), -item.latest_pivot))
            band.latest_pivot = self.index
            if band.start is None:
                band.start = bar.time
            return
        candidate = Band(f"{side}:{bar.time}", side, price, max(2 * self.tick, self.settings.zone_atr * atr),
                         atr, self.index)
        if candidate.state_at(bar.close, self.settings) == BREAK:
            return
        if len(bands) >= MAX_BANDS_PER_SIDE:
            evictable = [band for band in bands if not band.path]
            if not evictable:
                return
            bands.remove(min(evictable, key=lambda band: (band.start is not None, band.latest_pivot)))
        bands.append(candidate)

    def confirm_pivots(self, bar):
        if len(self.bars) < self.bars.maxlen or len(self.ranges) < ATR_LENGTH:
            return
        atr = sum(self.ranges) / ATR_LENGTH
        if atr <= 0:
            return
        center = self.bars[self.settings.pivot_strength]
        if all(center is other or center.low < other.low for other in self.bars):
            self.add_pivot(SUPPORT, center.low, atr, bar)
        if all(center is other or center.high > other.high for other in self.bars):
            self.add_pivot(RESISTANCE, center.high, atr, bar)

    def selected(self, bar):
        for side, bands in self.bands.items():
            active = (band for band in bands if band.start is not None)
            nearest = sorted(active, key=lambda band: (max(band.lower - bar.close, bar.close - band.upper, 0),
                                                       -band.latest_pivot, band.id))
            for band in nearest[:self.settings.zones_per_side]:
                local = len(band.model.encounters) >= self.settings.min_samples
                model = band.model if local else self.pool[side]
                samples = len(model.encounters)
                horizon = self.settings.horizon
                probabilities = model.probabilities(horizon) if samples >= self.settings.min_samples else (None,) * 3
                stats = ZoneStats("support" if side == SUPPORT else "resistance", band.touches, samples,
                                  "zone" if local else "side", horizon, *probabilities)
                yield Zone(band.id, band.start, bar.time, band.upper, band.lower, COLORS[side], "", stats)

    def update(self, bar, reporting):
        prices = (bar.open, bar.high, bar.low, bar.close)
        if (not all(isfinite(value) for value in prices)
                or not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high):
            return None
        self.index += 1
        previous = bar.close if self.previous_close is None else self.previous_close
        self.ranges.append(max(bar.high - bar.low, abs(bar.high - previous), abs(bar.low - previous)))
        self.bars.append(bar)
        for side in self.bands:
            self.update_bands(side, bar)
        self.confirm_pivots(bar)
        self.previous_close = bar.close
        if not reporting:
            return None
        current = {zone.id: zone for zone in self.selected(bar)}
        updates = [zone for key, zone in current.items()
                   if key not in self.published or zone.stats != self.published[key].stats]
        updates.extend(replace(zone, end=bar.time, stats=replace(zone.stats, active=False))
                       for key, zone in self.published.items() if key not in current)
        self.published = current
        return updates


def on_bar(ctx):
    if ctx.provisional:
        return None
    if "study" not in ctx.state:
        market = ctx.market or {}
        ctx.state["study"] = Study(ctx.parameters, market.get("tick_size") or market.get("point") or 0.0)
    return ctx.state["study"].update(ctx.bars[-1], ctx.reporting)
