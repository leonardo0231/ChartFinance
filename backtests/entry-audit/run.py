"""Offline replay of the existing local MetaQuotes Demo archives, one CF_REPLAY_YEAR per process."""
import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "confluence-v3"))
import replay
from chartfinance.research import program, simulator

SPLIT = int(datetime(2026, 7, 1, tzinfo=UTC).timestamp())
OLD = HERE.parent / "confluence-v4/strategy.py"
NEW = replay.ROOT / "examples/xauusd-m15-strategy.py"


def sha(source):
    return hashlib.sha256(source.encode()).hexdigest()


def candidate(source):
    # Isolate the body test, without changing the breakout length or allowing a delayed test.
    old = "and body > 0 and recovery"
    assert source.count(old) == 1
    return source.replace(old, "and body >= .35 * atr and recovery")


class Trace(replay.Replay):
    def __init__(self, name, source, history):
        if "_before_" not in name:
            self.simulation_type = simulator.Simulation
        super().__init__(name, source, history)
        self.rows = {}
        self.reasons = Counter()
        self.samples = {}
        self.waiting = None
        scope = self.program.on_bar.__globals__
        original = scope["pullback"]

        def observe(*args):
            plan, detail = original(*args)
            self.reason = "qualified" if plan else detail
            return plan, detail

        scope["pullback"] = observe

    def quotes(self, times, bids, asks):
        if self.waiting is not None:
            assert int(times[0]) >= self.waiting["decision_ms"]
            self.waiting.update(first_ms=int(times[0]), bid=float(bids[0]), ask=float(asks[0]))
            self.waiting = None
        super().quotes(times, bids, asks)

    def step(self, bar, *quotes):
        self.reason = "pending or resolving"
        prior = len(self.sim.signals)
        super().step(bar, *quotes)
        state = self.program.state
        new = self.sim.signals[prior:]
        t = bar["time"]
        if new and "limit" in new[0]:
            self.reason = "submitted"
            row = dict(bar=replay.iso(t), decision_ms=(t + 900)*1000, close=bar["close"],
                       atr=state["atr"], peak=replay.iso(state["attempted"][1]))
            self.rows[t] = self.waiting = row
        elif self.reason == "qualified":
            self.reason = "occupied"
        elif new:
            self.reason = new[0]["reason"]
        self.reasons[self.reason] += 1
        self.samples.setdefault(self.reason, dict(bar=bar, decision=replay.iso(t + 900), atr=state["atr"],
                                                  fast=state["smart_fast"], slow=state["smart_slow"]))

    def save(self, folder):
        sim = self.sim
        metrics = sim.result()["metrics"]
        trades = {t["signal_time"]: t for t in sim.trades}
        orders = [s for s in sim.signals if "limit" in s]
        assert len(self.rows) == len(orders)
        for s in orders:
            row = self.rows[s["signal_time"]]
            row.update(side=s["side"], limit=s["limit"], status=s["status"], setup=s["reason"])
            assert row["decision_ms"] == s["submitted_time_msc"]
            if s["status"] != "filled":
                continue
            sign = 1 if s["side"] == "buy" else -1
            fill = s["fill_price"]
            assert row["first_ms"] <= s["fill_time_msc"] < 1000*s["expires_at"]
            assert sign*(fill-s["limit"]) <= 0
            assert sign*(row["ask" if sign == 1 else "bid"]-s["limit"]) > 0
            row.update(entry_ms=s["fill_time_msc"], fill=fill, sl=s["fill_sl"], tp=s["fill_tp"])
            if (t := trades.get(s["signal_time"])) is not None:
                gross = sign * (t["exit_price"] - fill) * 10
                assert abs(gross - t["commission"] - t["swap"] - t["pnl"]) < 1e-7
                row.update(exit_ms=t["exit_time_msc"], exit=t["exit_price"], reason=t["exit_reason"],
                           gross=round(gross, 6), fees=t["commission"], pnl=round(t["pnl"], 6))
        assert len(trades) == len(sim.trades)
        closed_net = sum(t["pnl"] for t in sim.trades)
        open_fee = sim.position["entry_commission"] if sim.position else 0
        assert abs(closed_net - open_fee - metrics["realized_pnl"]) < 1e-6
        path = folder / (self.name + ".csv")
        with path.open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in self.rows.values() for k in r)))
            writer.writeheader()
            writer.writerows(self.rows.values())
        n = len(trades)
        hits = sum(t["exit_reason"] in ("target", "breakeven") for t in trades.values())
        return dict(metrics=metrics, bars=sum(self.reasons.values()), reasons=self.reasons, samples=self.samples,
                    plans=len(orders), statuses=Counter(s["status"] for s in orders),
                    buys=sum(s["side"] == "buy" for s in orders), hit_1R=hits,
                    expectancy=closed_net/n if n else None, ledger_sha256=sha(path.read_text(encoding="utf8")))


class SubmissionDeadline(Trace):
    """Sensitivity only: impose the Demo one-period submission ceiling, keeping research exits."""

    def quotes(self, times, bids, asks):
        if self.waiting is not None and int(times[0]) >= self.waiting["decision_ms"] + 900000:
            order, = self.sim.pending
            assert "limit" in order and order["submitted_time_msc"] == self.waiting["decision_ms"]
            order["status"] = "late_submission"
            self.sim.pending.clear()
        super().quotes(times, bids, asks)


def main():
    rates, bars, cursor = replay.load_history()
    assert np.all(np.diff(rates["time"]) > 0) and np.all(rates["time"] % 900 == 0)
    for b in bars:
        assert 0 < b["low"] <= min(b["open"], b["close"]) <= max(b["open"], b["close"]) <= b["high"] < np.inf
    baseline = OLD.read_text(encoding="utf8")
    fixed = NEW.read_text(encoding="utf8")
    sources = {"before": baseline, "fixed": fixed, "body": candidate(fixed)}
    prior = json.loads((OLD.parent / str(replay.YEAR) / "results.json").read_text())
    assert sha(baseline) == prior["source_sha256"]["v4"]
    folder = HERE / str(replay.YEAR)
    folder.mkdir(exist_ok=True)
    report = dict(python=sys.version, numpy=np.__version__, hashes={k:sha(s) for k,s in sources.items()},
                  code={p.name:sha(p.read_text(encoding="utf8")) for p in
                        (Path(__file__), Path(simulator.__file__), Path(program.__file__),
                         Path(replay.__file__), replay.PREV / "compare.py", HERE / "protocol.md")}, runs={})
    runs = []
    all_runs = []

    def start(t, i):
        if not runs or (t >= SPLIT and runs[0].name.startswith("dev")):
            part = "eval" if t >= SPLIT else "dev"
            runs[:] = [Trace(f"{part}_{key}_{mode}", src, bars[i-600:i])
                       for key, src in sources.items() for mode in ("base", "stress")]
            runs.append(SubmissionDeadline(f"{part}_deadline_stress", fixed, bars[i-600:i]))
            all_runs.extend(runs)

    digest, stats = replay.replay_history(rates, bars, cursor, runs, [], start)
    assert digest == prior["history_sha256"] and stats == prior["coverage"]
    report.update(history_sha256=digest, coverage=stats, parameters=dict(runs[0].program.parameters),
                  settings=[r.sim.settings for r in runs[:2]], instrument=runs[0].sim.instrument)
    for r in all_runs:
        result = r.save(folder)
        report["runs"][r.name] = result
        m = result["metrics"]
        print(replay.YEAR, r.name, result["bars"], result["plans"], result["statuses"], result["hit_1R"],
              round(m["realized_pnl"], 2), round(m["max_drawdown_pct"], 3), m["open_position"], flush=True)
    (folder / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
