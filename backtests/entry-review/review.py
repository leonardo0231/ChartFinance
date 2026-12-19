"""Offline XAUUSD M15 diagnostics. No MT5 connection, broker calls or workspace writes."""
import asyncio
import json
import sqlite3
import sys
import zlib
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from chartfinance.config import Config
from chartfinance.research.program import Program
from chartfinance.research.worker import evaluate
from chartfinance.trading.chart_signals import price_action

STRATEGY = (ROOT / "backtests/confluence-v2/baseline.py").read_text(encoding="utf-8")
INDICATOR = (ROOT / "examples/pa-signals.py").read_text(encoding="utf-8")


def stamp(t):
    # Preserve the stored chart clock. This does not infer the broker's UTC offset.
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M")


def review_runs(db):
    totals = Counter()
    snapshots = set()
    for row in db.execute("""
        SELECT b.result, b.snapshot_id, d.manifest FROM backtest_run b
        JOIN script_revision r ON r.id=b.revision_id JOIN dataset_snapshot d ON d.id=b.snapshot_id
        WHERE r.script_id='xauusd-m15-strategy' AND r.source=? AND b.status='completed'
        AND json_extract(b.settings,'$.parameters.combined')=1
        AND json_extract(d.manifest,'$.symbol')='XAUUSD' AND json_extract(d.manifest,'$.timeframe')='M15'
    """, (STRATEGY,)):
        result = json.loads(zlib.decompress(row["result"]))
        totals.update(runs=1, signals=len(result["signals"]), trades=len(result["trades"]))
        if row["snapshot_id"] not in snapshots:
            snapshots.add(row["snapshot_id"])
            manifest = json.loads(row["manifest"])
            totals.update(bars=manifest["bar_count"], ticks=manifest["tick_count"])
    print("Saved combined results for identical source", dict(totals))


def review_fills(db, bars):
    print("Signals by source", [tuple(row) for row in db.execute("""
        SELECT CASE WHEN s.source LIKE 'price-action:%' THEN 'price-action'
                    WHEN s.source LIKE 'smart-zones:%' THEN 'smart-zones' ELSE s.source END,
               COUNT(*), COUNT(json_extract(s.payload_json,'$.limit'))
        FROM signal_event s JOIN strategy_deployment d ON d.id=s.deployment_id
        JOIN script_revision r ON r.id=d.revision_id
        WHERE r.script_id='xauusd-m15-strategy' AND json_extract(d.parameters_json,'$.combined')=1
        AND s.symbol='XAUUSD' AND s.timeframe='M15' GROUP BY 1
    """)])
    print("Price Action Demo fills | bar, side, request action/type, simulated, quote, fill, SL, TP, inside zone")
    for row in db.execute("""
        SELECT s.bar_time, s.side, s.payload_json, o.fill_price, r.source=? AS same_source,
               a.request_json, a.quote_json
        FROM signal_event s JOIN order_intent o ON o.signal_id=s.id
        JOIN order_attempt a ON a.intent_id=o.id JOIN script_revision r ON r.id=s.revision_id
        JOIN strategy_deployment d ON d.id=s.deployment_id JOIN script_revision dr ON dr.id=d.revision_id
        WHERE dr.script_id='xauusd-m15-strategy' AND json_extract(d.parameters_json,'$.combined')=1
        AND o.mode='Demo' AND o.status='FILLED' AND s.symbol='XAUUSD' AND s.timeframe='M15'
        AND s.source LIKE 'price-action:%' ORDER BY s.bar_time
    """, (INDICATOR,)):
        t = row["bar_time"]
        window = [b for b in bars if b["time"] <= t][-600:]
        if not row["same_source"] or not window or window[-1]["time"] != t:
            print(stamp(t), "unmatched revision or history")
            continue
        p = Program(INDICATOR, "indicator")
        for bar in window:
            p.bar(bar, {}, capture=bar["time"] == t)
        buy = row["side"] == "buy"
        plots = p.plots.get("long_signal" if buy else "short_signal", {}).get("points", [])
        zones = {z["id"]: z for z in p.visuals if z["kind"] == "zone"}
        payload = json.loads(row["payload_json"])
        if not plots or not {"risk", "reward", row["side"] + "_zone"} <= zones.keys() or any(
            round(zones[zone][edge], 2) != payload[key]
            for zone, edge, key in [("risk", "bottom" if buy else "top", "sl"),
                                    ("reward", "top" if buy else "bottom", "tp")]
        ):
            print(stamp(t), "default indicator replay does not match")
            continue
        zone = zones[row["side"] + "_zone"]
        request, quote = json.loads(row["request_json"]), json.loads(row["quote_json"])
        fill = row["fill_price"]
        print(stamp(t), row["side"], request["action"], request["type"], round(plots[-1]["value"], 5),
              quote["ask" if buy else "bid"], fill, payload["sl"], payload["tp"], zone["bottom"] <= fill <= zone["top"])


async def check_same_bar_stop(bars):
    """Replay the actual chart adapter with a local evaluator and no order service."""
    class LocalResearch:
        async def evaluate_revision(self, key, window, parameters, *, signal_time):
            p = Program(INDICATOR, "indicator", parameters)
            result = evaluate(p, {"bars": window, "signal_time": signal_time})
            print("Visuals", [v["id"] for v in result["visuals"]], "active", bool(p.state.get("position")))
            return result

    t = 1796699700  # 2026-12-08 03:15 in stored bar time
    history = [bar for bar in bars if bar["time"] <= t]
    if len(history) >= 600 and history[-1]["time"] == t:
        print("Same-bar stop check", stamp(t))
        signals = await price_action(LocalResearch(), {"revision_id": "local", "parameters": {}},
                                     history, {"tick_size": 0.01})
        print("Adapter returned", signals)


def replay(bars, source, label):
    p = Program(source, "strategy", {"combined": True})
    counts = Counter()
    candidates, matches, plans = {}, set(), set()
    for i, bar in enumerate(bars):
        events = p.bar(bar, {"last_limit_fill_signal_time": None}, capture=i >= 600)
        if i < 600:
            continue
        counts["signals"] += len(events)
        setup = p.state.get("setup")
        if not setup or setup.index <= 600:
            continue
        if setup.index == i + 1:
            counts["breaks"] += 1
            counts["continuations"] += int(setup.continuation)
        if not setup.continuation or setup.lux_break is None or setup.origin is None:
            continue
        t = setup.time
        entry = setup.extreme + (setup.origin - setup.extreme) * p.parameters.depth
        gap = min((max(lo - entry, 0, entry - hi) for side, lo, hi, _ in p.state["smart_zones"]
                   if side == setup.side), default=float("inf"))
        if t not in candidates:
            candidates[t] = [i, i, setup.side, entry, gap]
        candidates[t][1] = i
        candidates[t][4] = min(candidates[t][4], gap)
        if gap == 0:
            matches.add(t)
        if p.state.get("plan"):
            plans.add(t)
    counts.update(with_lux=len(candidates), inside_zone=len(matches), distinct_plans=len(plans))
    print(label, dict(counts))
    return candidates


def check_windows(bars, candidates):
    print("Candidate | bar, direction, first limit, smallest zone gap, rolling checks, signals")
    for t, (start, end, side, entry, gap) in candidates.items():
        signals = checks = 0
        for i in range(start, end + 1):
            p = Program(STRATEGY, "strategy")
            for b in bars[max(0, i - 601):i]:
                p.bar(b, {}, capture=False)
            signals += len(p.bar(bars[i], {"last_limit_fill_signal_time": None}))
            s = p.state.get("setup")
            checks += int(bool(s and s.time == t and s.continuation and s.lux_break is not None))
        print(stamp(t), "buy" if side == 1 else "sell", round(entry, 2), round(gap, 2), checks, signals)


def main():
    with closing(sqlite3.connect(Config.from_env().db.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        bars = [dict(row) for row in db.execute("""
            SELECT time,open,high,low,close,tick_volume,real_volume,spread_points,is_closed
            FROM market_bar WHERE symbol='XAUUSD' AND timeframe='M15' AND is_closed=1
            AND connection_key LIKE 'mt5:%' ORDER BY time
        """)]
        if len(bars) <= 600 or db.execute("""
            SELECT COUNT(DISTINCT connection_key) FROM market_bar WHERE symbol='XAUUSD'
            AND timeframe='M15' AND is_closed=1 AND connection_key LIKE 'mt5:%'
        """).fetchone()[0] != 1:
            raise SystemExit("Requires a single MT5 XAUUSD M15 series with more than 600 closed bars.")
        print(len(bars), "closed bars", stamp(bars[0]["time"]), stamp(bars[-1]["time"]))
        review_runs(db)
        review_fills(db, bars)
    asyncio.run(check_same_bar_stop(bars))
    check_windows(bars, replay(bars, STRATEGY, "Original"))
    # Diagnostic controls only. Vary one guard per in-memory run. Never write the variants.
    for name, original, replacement in [
        ("Ignore volume", "if (volume_qualifies and previous", "if (previous"),
        ("Ignore location", "if not support:\n            return None, \"limit outside a matching Smart Zone\"",
         "if not support:\n            support = [(side, entry, entry, entry)]"),
    ]:
        if STRATEGY.count(original) != 1:
            raise SystemExit("Strategy changed. Review the diagnostic controls.")
        replay(bars, STRATEGY.replace(original, replacement), name)


if __name__ == "__main__":
    main()
