import asyncio
from pathlib import Path

import pytest

from chartfinance.market import Market
from chartfinance.mt5.adapter import PERIODS
from chartfinance.mt5.fixture import FixtureSource
from chartfinance.research.program import Program
from chartfinance.research.sdk import Bar
from chartfinance.research.service import Research
from chartfinance.research.worker import evaluate
from chartfinance.storage import migrate


SOURCE = (Path(__file__).resolve().parents[1] / "examples" / "markov-zones.py").read_text(encoding="utf-8")


def test_absorbing_probabilities_are_finite_horizon_and_sum_to_one():
    scope = Program(SOURCE).on_bar.__globals__
    model = scope["TransitionModel"]()
    inside, bounce, broken = (scope[key] for key in ("INSIDE", "BOUNCE", "BREAK"))
    model.add(((inside, inside), (inside, bounce)))
    model.add(((inside, bounce),))
    model.add(((inside, broken),))
    assert model.probabilities(1) == pytest.approx((0.5, 0.25, 0.25))
    assert model.probabilities(2) == pytest.approx((0.625, 0.3125, 0.0625))
    assert scope["TransitionModel"]().probabilities(6) == (0, 0, 1)
    for _ in range(scope["TRAINING_WINDOW"]):
        model.add(((inside, broken),))
    assert model.probabilities(2) == (0, 1, 0)


def test_zone_activation_waits_for_second_pivot_confirmation():
    program = Program(SOURCE, parameters={"pivot_strength": 1})

    def push(index, low, closed=True):
        program.bar({"time": 300 * index, "open": 109, "high": 113,
                     "low": low, "close": 109, "is_closed": closed}, {})

    for i in range(14):
        push(i, 107)
    push(14, 100)
    push(15, 104)
    push(16, 100.2)
    assert not program.visuals
    push(17, 104)
    zone, = program.visuals
    assert (zone["start"], zone["time"]) == (17 * 300, 17 * 300)
    assert zone["stats"]["side"] == "support"
    assert zone["stats"]["touches"] == 0 and zone["stats"]["bounce"] is None
    push(18, 100, closed=False)
    assert program.visuals == [zone]


@pytest.mark.parametrize("side", [1, -1])
def test_touch_stays_single_until_outcome_and_break_retires_zone(side):
    program = Program(SOURCE, parameters={"horizon": 3, "min_samples": 1})
    scope = program.on_bar.__globals__
    study = scope["Study"](program.parameters, 0.01)
    band = scope["Band"]("test", side, 100, 1, 2, 0, 0)
    study.bands[side].append(band)
    study.previous_close = 100 + side * 3

    def push(index, close, lower, upper):
        price = lambda value: 100 + side * value
        lo, hi = sorted((price(lower), price(upper)))
        return study.update(Bar(index * 60, price(close), hi, lo, price(close)), True)

    zone, = push(1, 0.2, -0.3, 3)
    assert zone.stats.touches == 0
    assert push(2, -0.2, -0.4, 0.3) == []
    zone, = push(3, 2.5, -0.2, 2.6)
    assert zone.stats.touches == 1 and zone.stats.scope == "zone"
    assert zone.stats.bounce > 0
    assert push(4, 0.1, -0.4, 2.6) == []
    retired, = push(5, -1.5, -1.7, 0.3)
    assert not retired.stats.active
    assert band not in study.bands[side]
    assert len(study.pool[side].encounters) == 2
    assert not study.pool[-side].encounters


def test_unresolved_encounter_and_pool_keep_local_touches_distinct():
    program = Program(SOURCE, parameters={"horizon": 2, "min_samples": 2})
    scope = program.on_bar.__globals__
    study = scope["Study"](program.parameters, 0.01)
    band = scope["Band"]("test", 1, 100, 1, 2, 0, 0)
    study.bands[1].append(band)
    study.previous_close = 103
    study.update(Bar(60, 102, 103, 99.8, 100.1), True)
    zone, = study.update(Bar(120, 100, 101, 99.7, 100.2), True)
    assert zone.stats.touches == 1 and zone.stats.samples == 1 and zone.stats.bounce is None
    assert study.update(Bar(180, 100.2, 102.5, 100, 100.3), True) == []
    study.pool[1].add(((scope["INSIDE"], scope["BOUNCE"]),))
    zone, = study.update(Bar(240, 100.3, 100.5, 100, 100.4), True)
    assert (zone.stats.touches, zone.stats.samples, zone.stats.scope) == (1, 2, "side")
    assert zone.stats.bounce > 0 and zone.stats.unresolved > 0


@pytest.mark.parametrize("timeframe", PERIODS)
def test_all_chart_intervals_are_causal(timeframe):
    fixture = FixtureSource(clock=lambda: 1_700_000_040)
    bars = fixture.bars("EURUSD", timeframe, None, None, 1300)
    market = {**fixture.symbols()[0], "timeframe": timeframe, "period": PERIODS[timeframe]}
    cut = bars[999]["time"]
    request = {"bars": bars, "emit_from": bars[250]["time"]}
    full = evaluate(Program(SOURCE, market=market), request)
    prefix = evaluate(Program(SOURCE, market=market), {**request, "bars": bars[:1000]})
    assert prefix["visuals"] == [item for item in full["visuals"] if item["time"] <= cut]
    assert prefix["visuals"] and not full["signals"]
    scores = [item["stats"] for item in full["visuals"] if item["stats"]["bounce"] is not None]
    assert scores
    assert all(data["bounce"] + data["break"] + data["unresolved"] == pytest.approx(1) for data in scores)


def test_bundled_zone_revision_previews_and_replays(tmp_path):
    async def scenario():
        db = tmp_path / "zones.sqlite3"
        migrate(db)
        market = Market(db, clock=lambda: 1_700_000_040)
        research = Research(db, market)
        await market.start()
        try:
            await research.start()
            revision = research.get_script("markov-zones")["latest_revision"]
            assert revision
            live = await research.preview({"symbol": "XAUUSD", "timeframe": "D1", "revision_id": revision, "limit": 200})
            assert live["diagnostics"] == [] and live["visuals"]
            snapshot = await research.create_snapshot({"symbol": "XAUUSD", "timeframe": "H1", "limit": 200, "warmup": 300})
            request = {"snapshot_id": snapshot["id"], "revision_id": revision}
            full = await research.preview(request)
            cutoff = snapshot["from"] + 20 * 3600
            replay = await research.preview({**request, "cutoff": cutoff})
            assert replay["diagnostics"] == [] and replay["visuals"]
            assert replay["visuals"] == [item for item in full["visuals"] if item["time"] <= cutoff]
        finally:
            await research.stop()
            await market.stop()

    asyncio.run(scenario())
