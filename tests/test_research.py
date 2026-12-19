import asyncio
import json
from pathlib import Path
import os

import pytest

from chartfinance.market import Market
from chartfinance.mt5.fixture import FixtureSource
from chartfinance.research import Research, ResearchError
from chartfinance.research.program import Program
from chartfinance.research.simulator import backtest
from chartfinance.storage import migrate

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def bar(time, opening, high=None, low=None, close=None):
    return {
        "time": time, "open": opening, "high": opening if high is None else high,
        "low": opening if low is None else low, "close": opening if close is None else close,
        "tick_volume": 4, "spread_points": 0, "is_closed": True,
    }


def example(id):
    return (EXAMPLES / f"{id}.py").read_text(encoding="utf-8")


def test_reference_indicators():
    for name, params, values in (
        ("sma", {"length": 3}, {"sma": 6.0}),
        ("ema", {"length": 3}, {"ema": 6.0}),
        ("rsi", {"length": 3}, {"rsi": 100}),
        ("macd", {"fast": 2, "slow": 3, "signal": 2},
         {"macd": 0.5, "signal": 0.5, "difference": 0}),
    ):
        program = Program(example(name), "indicator", params)
        for index in range(1, 8):
            program.bar(bar(index * 60, index), {})
        for key, expected in values.items():
            assert program.plots[key]["points"][-1]["value"] == pytest.approx(expected)


def test_price_action_signals_matches_tea_fixture():
    program = Program(example("pa-signals"), "indicator")
    bars = FixtureSource().bars("XAUUSD", "M15", None, None, 601, now=1795003200)
    for row in bars:
        if row["is_closed"]:
            assert program.bar(row, {}) == []

    assert program.manifest["parameters"]["depth"] == {
        "type": "number", "default": 0.705, "min": 0.3, "max": 0.9, "title": "Limit entry retracement",
    }
    pending = program.plots["pending_entry"]
    assert pending["line_breaks"] and pending["width"] == 2
    assert {p["time"]: p["value"] for p in pending["points"]}[1794508200] == pytest.approx(2677.28475)
    assert not program.plots["long_signal"]["visible"]
    visuals = {(v["id"], v.get("start", v["time"]), v["end"] if v["kind"] == "segment" else None): v
               for v in program.visuals}
    assert len(visuals) == 220
    zone = visuals["sell_zone", 1794495600, None]
    assert (zone["end"], zone["color"]) == (1794507300, "#7b8cde29")
    assert (zone["top"], zone["bottom"]) == pytest.approx((2682.98712, 2681.32056))
    segment = visuals["choch_down", 1794470400, 1794474900]
    assert (segment["width"], segment["text"], segment["first"]) == (2, "CHoCH", 2681.34)
    marker = visuals["long", 1794517200, None]
    assert (marker["style"], marker["location"], marker["size"]) == ("triangleup", "belowbar", "small")


def test_closed_outputs_do_not_use_future_data():
    original = [bar(i * 60, opening) for i, opening in enumerate((3, 2, 1, 4, 2, 6), 1)]
    edited = original[:3] + [bar(240, 9), bar(300, 10), bar(360, 11)]

    def calc(bars):
        program = Program(example("sma"), "indicator", {"length": 3})
        for row in bars:
            program.bar(row, {})
        return [p for p in program.plots["sma"]["points"] if p["time"] <= 180]

    assert calc(original) == calc(edited) == [{"time": 180, "value": 2}]


def test_numpy_scalar_outputs_and_pinned_dependency():
    source = """
import numpy as np
META = indicator("NumPy plot")
def on_bar(ctx):
    return Plot("series", np.float32(ctx.close[-1]))
"""
    program = Program(source)
    program.bar(bar(60, 13), {})
    assert program.manifest["dependencies"]["numpy"]
    assert program.plots["series"]["points"][0]["value"] == 13


def settings():
    return {
        "model": "ohlc", "initial_cash": 100, "commission": 0.5,
        "slippage_points": 0, "volume": 1, "sl": 8, "tp": 12, "spread_points": None,
        "swap_per_lot_per_day": 0, "currency_conversion": 1,
    }


def execution_snapshot(end):
    return {"timeframe": "M1", "from": 0, "to": end, "instrument": {"point": 1, "contract_size": 1}}


def test_ohlc_next_open_stop_first_and_gap():
    def run(bars):
        program = Program(
            'META = strategy("Next open")\ndef on_bar(ctx):\n'
            '    return Signal("buy") if ctx.time == 0 else None\n'
        )
        return backtest(program, bars, [], execution_snapshot(180), settings(), lambda _: None)

    event = run([bar(0, 9), bar(60, 10, 13, 7, 11), bar(120, 10)])
    signal = event["signals"][0]
    assert (signal["signal_time"], signal["submitted_time"], signal["fill_time"]) == (0, 60, 60)
    assert (event["trades"][0]["exit_price"], event["trades"][0]["pnl"]) == (8, -3)
    assert event["metrics"]["ambiguous_bars"] == 1
    assert event["metrics"]["max_drawdown"] == 3
    gap = run([bar(0, 9), bar(60, 10), bar(120, 7)])
    assert gap["trades"][0]["exit_price"] == 7
    assert gap["metrics"]["profit_factor"] == 0
    assert gap["metrics"]["costs"] == 1


def test_ticked_same_millisecond_order_and_no_bar_lookahead():
    source = """
META = strategy("Ordered ticks")
def on_tick(ctx):
    assert ctx.bars.count == 0
    if ctx.tick.sequence == 0:
        return Signal("buy")
"""
    params = {**settings(), "model": "tick", "sl": None, "tp": None}
    ticks = [
        {"time_msc": 59_999, "sequence": 0, "bid": 9, "ask": 10},
        {"time_msc": 59_999, "sequence": 1, "bid": 10, "ask": 11},
    ]
    result = backtest(Program(source), [bar(0, 10)], ticks, execution_snapshot(60), params, lambda _: None)
    assert result["signals"][0]["fill_sequence"] == 1
    assert result["signals"][0]["fill_price"] == 11


def test_tick_limit_fills_at_executable_quote_then_moves_stop_at_one_r():
    source = '''
META = strategy("Tick limit")
def on_bar(ctx):
    if ctx.time == 0:
        return Signal("buy", limit=100, sl=95, tp1=105, tp=115, breakeven=True, rr=3)
'''
    ticks = [{"time_msc": stamp, "bid": bid, "ask": ask} for stamp, bid, ask in (
        (59_999, 98, 99), (60_000, 99, 100.1), (60_001, 98.8, 99),
        (60_002, 103, 103.1), (60_003, 98.8, 99),
    )]
    result = backtest(Program(source), [bar(0, 101), bar(60, 101)], ticks, execution_snapshot(120),
                      {**settings(), "model": "tick"}, lambda _: None)
    signal, = result["signals"]
    assert signal["fill_time_msc"] == 60_001
    assert (signal["fill_price"], signal["fill_sl"], signal["fill_tp1"], signal["fill_tp"]) == (99, 95, 103, 111)
    trade, = result["trades"]
    assert (trade["exit_reason"], trade["exit_price"]) == ("breakeven", 98.8)


def test_tick_limit_replacement_and_cancellation_precede_the_boundary_quote():
    source = '''
META = strategy("Replace and cancel")
def on_bar(ctx):
    if ctx.time == 0:
        return Signal("sell", limit=105, sl=110, tp=95)
    if ctx.time == 60:
        return Signal("sell", limit=106, sl=111, tp=96)
    if ctx.time == 120:
        return Signal("cancel")
'''
    ticks = [{"time_msc": stamp, "bid": bid, "ask": ask} for stamp, bid, ask in (
        (60_000, 104, 105), (120_000, 105, 106), (180_000, 106, 107),
    )]
    result = backtest(Program(source), [bar(time, 104) for time in range(0, 240, 60)], ticks,
                      execution_snapshot(240), {**settings(), "model": "tick"}, lambda _: None)
    assert [event["status"] for event in result["signals"]] == ["replaced", "canceled", "cancellation"]
    assert not result["trades"] and not result["metrics"]["open_position"]


def test_revisions_snapshots_backtests_and_diagnostics(tmp_path):
    async def scenario():
        db = tmp_path / "project.sqlite3"
        migrate(db)
        market = Market(db, clock=lambda: 1_700_000_040)
        research = Research(db, market)
        await market.start()
        try:
            await research.start()
            chosen = research.get_script("sma")
            original_revision = chosen["latest_revision"]
            revision = research.get_revision(original_revision)
            assert revision["manifest"]["parameters"]["length"]["default"] == 20
            bad_draft = 'META = indicator("broken")\ndef on_bar(ctx)\n    return None'
            research.save_draft("sma", {"source": bad_draft})
            diagnostic = (await research.validate("sma", {}))["diagnostics"][0]
            assert diagnostic["line"] == 2 and diagnostic["column"] > 0
            with pytest.raises(ResearchError, match="SyntaxError"):
                await research.save_revision("sma", {})
            assert research.get_script("sma")["latest_revision"] == original_revision
            confirmed = await research.preview({
                "revision_id": original_revision, "symbol": "EURUSD", "timeframe": "M1",
                "limit": 160, "parameters": {"length": 5},
            })
            assert not confirmed["diagnostics"] and confirmed["plots"][0]["id"] == "sma"
            assert confirmed["provisional"]

            snapshot = await research.create_snapshot({"symbol": "EURUSD", "timeframe": "M1", "limit": 300})
            assert snapshot["bar_count"] == 300 and snapshot["warmup_count"] == 120
            data = research.get_snapshot(snapshot["id"], include_data=True)
            assert data["bars"][120]["time"] == snapshot["from"]
            assert data["bars"][-1]["time"] < snapshot["to"]
            assert data["bars"][-1]["is_closed"]
            replay_preview = await research.preview({
                "revision_id": original_revision, "snapshot_id": snapshot["id"],
                "cutoff": snapshot["from"] + 2 * 60, "timeframe": "M1",
            })
            assert len(replay_preview["plots"][0]["points"]) == 3
            single_point = await research.preview({
                "revision_id": original_revision, "snapshot_id": snapshot["id"],
                "cutoff": snapshot["from"], "limit": 1,
            })
            assert single_point["plots"][0]["points"][0]["time"] == snapshot["from"]
            with pytest.raises(ResearchError, match="another symbol"):
                await research.preview({
                    "revision_id": original_revision, "snapshot_id": snapshot["id"], "symbol": "USDJPY",
                })

            strategy = research.get_script("ema-cross")["latest_revision"]
            run_params = {"snapshot_id": snapshot["id"], "revision_id": strategy}
            a = await research.create_backtest(run_params)
            b = await research.create_backtest(run_params)
            for _ in range(200):
                a = research.get_backtest(a["id"])
                b = research.get_backtest(b["id"])
                if all(run["status"] not in ("queued", "running") for run in (a, b)):
                    break
                await asyncio.sleep(0.02)
            assert a["status"] == b["status"] == "completed", (a["error"], b["error"])
            assert a["result"] == b["result"]
            assert a["result"]["metrics"]["trade_count"] > 0
            assert research.export(a["id"], "csv").splitlines()[0].startswith("id,side,volume")
            assert research.trades(a["id"], 1, 1)["offset"] == 1

            split = snapshot["from"] + 150 * 60
            training = await research.create_backtest({**run_params, "sample": "in_sample", "split": split})
            holdout = await research.create_backtest({**run_params, "sample": "out_of_sample", "split": split})
            for _ in range(150):
                training = research.get_backtest(training["id"])
                holdout = research.get_backtest(holdout["id"])
                if all(run["status"] not in ("queued", "running") for run in (training, holdout)):
                    break
                await asyncio.sleep(0.02)
            assert training["status"] == holdout["status"] == "completed"
            assert training["result"]["equity"][-1]["time"] < split
            assert holdout["result"]["equity"][0]["time"] == split
            assert holdout["result"]["metadata"]["snapshot"]["sha256"] == snapshot["sha256"]

            shallow = await research.create_snapshot({
                "symbol": "EURUSD", "timeframe": "M1", "model": "tick", "limit": 30, "tick_limit": 10,
            })
            with pytest.raises(ResearchError, match="tick coverage"):
                await research.create_backtest({"snapshot_id": shallow["id"], "revision_id": strategy})

            complete = await research.create_snapshot({
                "symbol": "EURUSD", "timeframe": "M1", "model": "tick", "limit": 80,
            })
            assert complete["tick_coverage"]["missing_bar_count"] == 0
            assert shallow["tick_coverage"]["missing_bar_count"] > 0
            tick_run = await research.create_backtest({"snapshot_id": complete["id"], "revision_id": strategy})
            for _ in range(150):
                tick_run = research.get_backtest(tick_run["id"])
                if tick_run["status"] not in ("queued", "running"):
                    break
                await asyncio.sleep(0.02)
            assert tick_run["status"] == "completed", tick_run["error"]
            assert tick_run["result"]["metadata"]["snapshot"]["tick_count"] == 400
            assert tick_run["result"]["metadata"]["time_precision"] == "tick milliseconds"

            queued = await research.create_backtest(run_params)
            canceled = await research.cancel_backtest(queued["id"])
            assert canceled["status"] == "canceled"
        finally:
            await research.stop()
            await market.stop()

    asyncio.run(scenario())


def test_script_worker_deadline_and_followup(tmp_path):
    async def scenario():
        db = tmp_path / "slow.sqlite3"
        migrate(db)
        research = Research(db, market=None)
        with pytest.raises(ResearchError, match="Calculation exceeded") as current:
            await research._worker({"operation": "validate", "source": "while True: pass"}, timeout=0.3)
        assert current.value.code == "SCRIPT_TIMEOUT"
        result = await research._worker(
            {"operation": "validate", "source": example("sma"), "kind": "indicator"}, timeout=3,
        )
        assert not result["diagnostics"]
        if os.name == "nt":
            exhausted = await research._worker({
                "operation": "validate", "source": "allocate = bytearray(1024 * 1024 * 1024)",
            }, timeout=3)
            assert exhausted["diagnostics"][0]["message"].startswith("MemoryError:")

    asyncio.run(scenario())


def test_parameter_sweep_persists_cell_runs_and_supports_cancellation(tmp_path):
    async def scenario():
        db = tmp_path / "sweeps.sqlite3"
        migrate(db)
        market = Market(db, clock=lambda: 1_700_000_040)
        research = Research(db, market)
        await research.start()
        try:
            snapshot = await research.create_snapshot({"symbol": "EURUSD", "timeframe": "M1", "limit": 120})
            revision = research.get_script("ema-cross")["latest_revision"]
            axes = [
                {"name": "fast", "min": 8, "max": 10, "steps": 2},
                {"name": "slow", "min": 20, "max": 22, "steps": 2},
            ]
            settings = {"snapshot_id": snapshot["id"], "revision_id": revision, "axes": axes, "commission": 2}
            with pytest.raises(ResearchError, match="whole-number step"):
                await research.create_sweep({
                    **settings, "axes": [{**axes[0], "max": 11, "steps": 3}, axes[1]],
                })
            first = await research.create_sweep(settings)
            assert first["status"] == "queued" and len(first["cells"]) == 4
            with pytest.raises(ResearchError, match="current sweep"):
                await research.create_sweep(settings)
            last_cell = first["cells"][-1]
            assert (await research.cancel_backtest(last_cell["run_id"]))["status"] == "canceled"
            for _ in range(200):
                finished = research.get_sweep(first["id"])
                if finished["status"] not in ("queued", "running"):
                    break
                await asyncio.sleep(0.02)
            assert finished["status"] == "completed", finished
            assert [cell["status"] for cell in finished["cells"]] == ["completed"] * 3 + ["canceled"]
            for cell in finished["cells"][:3]:
                run = research.get_backtest(cell["run_id"])
                assert run["snapshot_id"] == snapshot["id"] and run["revision_id"] == revision
                assert run["settings"]["commission"] == 2
                assert run["settings"]["parameters"] == {"fast": 8 + cell["x"] * 2, "slow": 20 + cell["y"] * 2}
                assert run["result"]["metrics"]["return_pct"] == cell["return_pct"]

            second = await research.create_sweep(settings)
            for _ in range(100):
                second = research.get_sweep(second["id"])
                if any(cell["status"] == "running" for cell in second["cells"]):
                    break
                await asyncio.sleep(0.01)
            canceled = await research.cancel_sweep(second["id"])
            assert canceled["status"] == "canceled"
            assert all(cell["status"] == "canceled" for cell in canceled["cells"])
        finally:
            await research.stop()
            await market.stop()
        reopened = Research(db, market)
        listed = reopened.list_sweeps()
        assert [sweep["status"] for sweep in listed] == ["canceled", "completed"]
        assert reopened.get_sweep(first["id"])["cells"] == finished["cells"]

    asyncio.run(scenario())


def test_shipped_revisions_seed_without_starting_a_worker(tmp_path, monkeypatch):
    db = tmp_path / "fresh.sqlite3"
    migrate(db)
    research = Research(db, None)

    async def slow_worker(*args, **kwargs):
        pytest.fail("Service startup must not launch an example script worker")

    monkeypatch.setattr(research, "_worker", slow_worker)
    asyncio.run(research.start())
    scripts = research.list_scripts()
    shipped = json.loads((EXAMPLES / "revisions.json").read_text(encoding="utf-8"))
    assert {"sma", "ema", "rsi", "macd", "ema-cross", "pa-signals"} <= shipped.keys()
    seeded = [script for script in scripts if script["latest_revision"]]
    assert {script["id"] for script in seeded} == shipped.keys()
    for script in seeded:
        revision = research.get_revision(script["latest_revision"])
        assert revision["source"] == example(script["id"])
        assert revision["manifest"] == Program(revision["source"], script["kind"]).manifest
    asyncio.run(research.start())
    assert research.list_scripts() == scripts


@pytest.mark.parametrize("draft", [None, "# local changes"])
@pytest.mark.parametrize("filename", ["confluence-v2/baseline.py", "confluence-v2/strategy.py",
                                      "confluence-v3/strategy.py", "confluence-v4/strategy.py"])
def test_confluence_upgrades_once_and_preserves_revisions_and_drafts(tmp_path, draft, filename):
    import hashlib
    db = tmp_path / "old.sqlite3"
    migrate(db)
    research = Research(db, None)
    old = (EXAMPLES.parent / "backtests" / filename).read_text(encoding="utf-8")
    key = "xauusd-m15-strategy"
    with research.connection() as conn:
        conn.execute("INSERT INTO script VALUES (?,?,?,?,?)", (key, "Gold", "strategy", draft or old, "0"))
        conn.execute("INSERT INTO script_revision VALUES (?,?,?,?,?,?,?)",
                     ("original", key, 1, old, hashlib.sha256(old.encode()).hexdigest(), "{}", "0"))
    asyncio.run(research.start())
    asyncio.run(research.start())
    saved = research.get_script(key)
    assert saved["source"] == (draft or example(key))
    new, original = saved["revisions"]
    assert original["source"] == old and original["id"] == "original"
    assert new["number"] == 2 and new["source"] == example(key)

