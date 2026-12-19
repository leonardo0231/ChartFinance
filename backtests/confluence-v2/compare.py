"""Replay identical ordered quotes through both strategy revisions with the project simulator."""
import csv
import hashlib
import json
import sys
import re
from collections import Counter
from datetime import datetime, UTC
from pathlib import Path

import numpy as np
from capture import CACHE, START, YEAR

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from chartfinance.research.program import Program
from chartfinance.research.simulator import Simulation
from chartfinance.trading.broker import round_to_tick

SPLIT = int(datetime(YEAR, 10, 1, tzinfo=UTC).timestamp())
SOURCE = {"original": HERE / "baseline.py", "revised": HERE / "strategy.py"}
INSTRUMENT = {"point": .01, "contract_size": 100, "volume_min": .01, "volume_step": .01}


def iso(t):
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M:%S")


class ArchivedSimulation(Simulation):
    """Keep V2–V4 ledgers reproducible with engine 3's gap-through-stop rejection."""

    def _fill_limit(self, time_msc, bid, ask, sequence, *, was_resting):
        super()._fill_limit(time_msc, bid, ask, sequence, was_resting=False)


class Run:
    simulation_type = ArchivedSimulation

    def __init__(self, name, source, history, stress=False, *, parameters=None):
        self.name = (f"{YEAR}_" if YEAR != 2026 else "") + name
        self.program = Program(source, "strategy", {"combined": True, **(parameters or {})})
        self.fixed = name.endswith("_fixed")
        self.sim = self.simulation_type(dict(model="tick", initial_cash=10000, volume=.10, currency_conversion=1,
                                   commission=3.5 if stress else 0, slippage_points=5 if stress else 0,
                                   swap_per_lot_per_day=0, spread_points=None), INSTRUMENT)
        assert len(history) >= 600
        for bar in history[-600:]:
            self.program.bar(bar, self.sim.portfolio(), capture=False)

    def quotes(self, times, bids, asks):
        sim = self.sim
        # Neither strategy has an on_tick handler. Flat, order-free ticks cannot change equity.
        i = 0
        while i < len(times) and (sim.pending or sim.limit_order or sim.position):
            tick = dict(time_msc=int(times[i]), bid=float(bids[i]), ask=float(asks[i]), sequence=i)
            sim.tick(tick)
            i += 1
        sim.last_bid, sim.last_ask = float(bids[-1]), float(asks[-1])

    def step(self, bar, times, bids, asks):
        self.quotes(times, bids, asks)
        sim = self.sim
        for signal in self.program.bar(bar, sim.portfolio()):
            if self.fixed and "limit" in signal:
                # Demo sends the original fixed SL and final TP to MT5, rounded to a cent.
                signal = {**signal, "breakeven": False, "sl": round_to_tick(signal["sl"], .01),
                          "tp": round_to_tick(signal["tp"], .01)}
                signal.pop("rr", None)
            sim.signal(signal, (bar["time"] + 900) * 1000)
        sim.mark(bar["time"])

    def save(self):
        result = self.sim.result()
        trades = result["trades"]
        filled = {s["signal_time"]: s for s in result["signals"] if s["status"] == "filled"}
        exits = Counter(t["exit_reason"] for t in trades)
        n = len(trades)
        inside = 0
        for s in filled.values():
            match = re.search(r"(\d+\.\d+)–(\d+\.\d+)", s["reason"])
            if match:
                lower, upper = map(float, match.groups())
                inside += int(lower <= s["fill_price"] <= upper)
        summary = {**result["metrics"], "exits": dict(exits), "fills": len(filled),
                   "signals": dict(Counter(s["status"] for s in result["signals"])),
                   "plans": sum("limit" in s for s in result["signals"]),
                   "inside_overlap": inside if "revised" in self.name else None,
                   "reached_1R_pct": 100 * (exits["target"] + exits["breakeven"]) / n if n and not self.fixed else None,
                   "aligned_fills": sum(s["fill_price"] <= s["limit"] if s["side"] == "buy"
                                        else s["fill_price"] >= s["limit"] for s in filled.values())}
        print(self.name, summary, flush=True)
        if trades:
            with (HERE / (self.name + ".csv")).open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["bar", "entry_time", "exit_time", "side", "limit", "fill", "sl", "tp1",
                                 "tp", "exit", "outcome", "net_usd", "reason"])
                for t in trades:
                    s = filled[t["signal_time"]]
                    writer.writerow([iso(t["signal_time"]), iso(t["entry_time"]), iso(t["exit_time"]), t["side"],
                                     s["limit"], t["entry_price"], s["fill_sl"], s["fill_tp1"], s["fill_tp"],
                                     t["exit_price"], t["exit_reason"], round(t["pnl"], 2), s["reason"]])
        return summary


def main():
    rates = np.load(CACHE / "bars.npy")
    bars = [dict(time=int(r["time"]), open=float(r["open"]), high=float(r["high"]), low=float(r["low"]),
                 close=float(r["close"]), real_volume=int(r["real_volume"]), tick_volume=int(r["tick_volume"]),
                 spread_points=int(r["spread"])) for r in rates]
    sources = {k: v.read_text(encoding="utf-8") for k, v in SOURCE.items()}
    runs = []
    rebuilt = []
    coverage = Counter()
    fingerprint = hashlib.sha256(rates.tobytes())
    cursor = int(np.searchsorted(rates["time"], START.timestamp()))
    for path in sorted(CACHE.glob("*.npz")):
        with np.load(path) as ticks:
            times, bids, asks = ticks["time"], ticks["bid"], ticks["ask"]
        for array in (times, bids, asks):
            fingerprint.update(array)
        valid = np.isfinite(bids) & np.isfinite(asks) & (bids > 0) & (asks >= bids)
        coverage["invalid"] += int((~valid).sum())
        times, bids, asks = times[valid], bids[valid], asks[valid]
        coverage["quotes"] += len(times)
        edges = np.r_[0, np.flatnonzero(np.diff(times // 900000)) + 1, len(times)]
        for lo, hi in zip(edges, edges[1:]):
            t = int(times[lo] // 900000 * 900)
            b = bars[cursor]
            if b["time"] < t:
                raise ValueError(f"No executable quotes at {iso(b['time'])}")
            if not runs or (bars[cursor-1]["time"] < SPLIT <= t and YEAR == 2026):
                part = "oct_dec" if runs else "full"
                for key, src in sources.items():
                    runs.append(Run(key + "_" + part, src, bars[cursor-600:cursor]))
                    if part == "full":
                        runs.append(Run(key + "_stress", src, bars[cursor-600:cursor], True))
                        runs.append(Run(key + "_fixed", src, bars[cursor-600:cursor]))
                        rebuilt.append(Run(key + "_rebuilt", src, bars[cursor-600:cursor]))
            bid = bids[lo:hi]
            coverage["used"] += len(bid)
            derived = dict(time=t, open=float(bid[0]), high=float(bid.max()), low=float(bid.min()),
                           close=float(bid[-1]), tick_volume=len(bid), real_volume=0)
            for run in rebuilt:
                run.step(derived, times[lo:hi], bid, asks[lo:hi])
            if t < b["time"]:
                coverage["extra_intervals"] += 1
                coverage["extra_quotes"] += len(bid)
                for run in runs:
                    run.quotes(times[lo:hi], bid, asks[lo:hi])
                continue
            cursor += 1
            coverage["bars"] += 1
            if (bid[0], bid.max(), bid.min(), bid[-1]) != (b["open"], b["high"], b["low"], b["close"]):
                coverage["ohlc_differences"] += 1
            for run in runs:
                run.step(b, times[lo:hi], bid, asks[lo:hi])
    assert cursor == len(bars) and coverage["quotes"] == coverage["used"]
    assert len(runs) == (8 if YEAR == 2026 else 6)
    report = dict(coverage=dict(coverage), history_sha256=fingerprint.hexdigest(),
                  source_sha256={k: hashlib.sha256(s.encode()).hexdigest() for k, s in sources.items()},
                  first_bar=iso(next(b["time"] for b in bars if b["time"] >= START.timestamp())),
                  last_bar=iso(bars[-1]["time"]), runs={run.name: run.save() for run in runs + rebuilt})
    print(coverage)
    output = "results.json" if YEAR == 2026 else f"{YEAR}_results.json"
    (HERE / output).write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
