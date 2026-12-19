"""One local archive per CF_REPLAY_YEAR. No provider calls."""
import csv
import json
import sys
from collections import Counter
from datetime import datetime, UTC
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "entry-audit"))
from run import NEW, SPLIT, replay, sha, simulator, program


class ExitReplay(replay.Replay):
    simulation_type = simulator.Simulation

    def __init__(self, name, source, history, fixed):
        super().__init__(name, source, history)
        self.fixed = fixed
        self.decisions = {}
        self.reviews = 0

    def step(self, bar, *quotes):
        before = len(self.sim.signals)
        super().step(bar, *quotes)
        pos = self.sim.position
        if pos:
            self.reviews += 1
        for event in self.sim.signals[before:]:
            if event["side"] == "close":
                assert pos and pos["entry_time_msc"] < event["submitted_time_msc"]
                assert pos["signal_time"] not in self.decisions
                self.decisions[pos["signal_time"]] = event

    def save(self, folder):
        metrics = self.sim.result()["metrics"]
        orders = {s["signal_time"]: s for s in self.sim.signals if "limit" in s}
        rows = []
        for t in self.sim.trades:
            s = orders[t["signal_time"]]
            decision = self.decisions.get(t["signal_time"])
            if decision:
                assert decision["submitted_time_msc"] <= t["exit_time_msc"]
                assert decision["status"] == ("filled" if t["exit_reason"] == "close" else "no_position")
            sign = 1 if t["side"] == "buy" else -1
            assert s["submitted_time_msc"] <= t["entry_time_msc"] < s["expires_at"]*1000
            assert abs(sign*(t["exit_price"]-t["entry_price"])*10-t["commission"]-t["pnl"]) < 1e-7
            rows.append(dict(bar=replay.iso(t["signal_time"]), side=t["side"], limit=s["limit"],
                             entry_ms=t["entry_time_msc"], entry=t["entry_price"], sl=s["fill_sl"],
                             tp1=s["fill_tp1"], tp=s["fill_tp"],
                             review_ms=decision["submitted_time_msc"] if decision else None,
                             veto=decision["reason"] if decision else None,
                             exit_ms=t["exit_time_msc"], exit=t["exit_price"], reason=t["exit_reason"],
                             gross=round(t["gross_pnl"], 6), fee=round(t["commission"], 6), net=round(t["pnl"], 6)))
        assert not metrics["open_position"] and abs(sum(r["net"] for r in rows)-metrics["net_return"]) < 1e-6
        path = folder / (self.name + ".csv")
        with path.open("w", newline="", encoding="utf8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        data = dict(metrics=metrics, plans=len(orders), reviews=self.reviews, exits=Counter(r["reason"] for r in rows),
                    vetoes=Counter(r["veto"] for r in rows if r["veto"]),
                    expectancy=metrics["net_return"]/len(rows), ledger=sha(path.read_text(encoding="utf8")))
        return data, rows


def paired(a, b):
    def indexed(rows):
        return {(r["bar"], r["side"], r["entry_ms"], r["entry"]):r for r in rows}

    old, new = indexed(a), indexed(b)
    shared = old.keys() & new.keys()
    early = [k for k in shared if new[k]["reason"] == "close"]
    deltas = [round(new[k]["net"] - old[k]["net"], 6) for k in early]
    monthly = {}
    for rows in (a, b):
        for r in rows:
            month = datetime.fromtimestamp(r["exit_ms"]/1000, UTC).strftime("%Y-%m")
            monthly.setdefault(month, [0, 0])[int(rows is b)] += r["net"]
    return dict(shared=len(shared), early_shared=len(early), better=sum(d>0 for d in deltas),
                worse=sum(d<0 for d in deltas), early_delta=round(sum(deltas), 2),
                original_exits=Counter(old[k]["reason"] for k in early),
                exit_month_current_review={m:[round(x, 2) for x in v] for m,v in monthly.items()})


def main():
    folder = HERE / str(replay.YEAR)
    folder.mkdir(exist_ok=True)
    original = NEW.read_text(encoding="utf8")
    overlay = (HERE / "exit_rule.py").read_text(encoding="utf8")
    sources = {"current":original, "review":original + "\n" + overlay}
    prior = json.loads((HERE.parent / "entry-audit" / str(replay.YEAR) / "results.json").read_text())
    assert sha(original) == prior["hashes"]["fixed"]
    rates, bars, cursor = replay.load_history()
    runs, groups = [], {}

    def start(t, i):
        part = "eval" if t >= SPLIT else "dev"
        if part not in groups:
            runs.clear()
            groups[part] = []
            for mode in ("research_stress", "research_base", "fixed_stress"):
                pair = [ExitReplay(f"{part}_{key}_{mode}", src, bars[i-600:i], mode.startswith("fixed"))
                        for key, src in sources.items()]
                groups[part].append((mode, pair))
                runs.extend(pair)

    digest, stats = replay.replay_history(rates, bars, cursor, runs, [], start)
    assert digest == prior["history_sha256"] and stats == prior["coverage"]
    report = dict(history_sha256=digest, coverage=stats, hashes={k:sha(s) for k,s in sources.items()},
                  code={p.name:sha(p.read_text(encoding="utf8")) for p in
                        (Path(__file__), Path(simulator.__file__), Path(program.__file__), Path(replay.__file__),
                         replay.PREV / "compare.py", HERE / "protocol.md", HERE / "exit_rule.py")},
                  settings=[runs[i].sim.settings for i in (0,2)], instrument=runs[0].sim.instrument,
                  parameters=dict(runs[0].program.parameters), python=sys.version, numpy=np.__version__,
                  runs={}, pairs={})
    for part, pairs in groups.items():
        for mode, pair in pairs:
            ledgers = []
            for run in pair:
                data, rows = run.save(folder)
                if part == "dev":
                    assert all(r["exit_ms"] < SPLIT*1000 for r in rows)
                else:
                    assert all(r["entry_ms"] >= SPLIT*1000 for r in rows)
                if run is pair[0] and not run.fixed:
                    assert data["metrics"] == prior["runs"][part+"_fixed_"+mode.split("_")[-1]]["metrics"]
                report["runs"][run.name] = data
                ledgers.append(rows)
                m = data["metrics"]
                print(replay.YEAR, run.name, len(rows), round(m["net_return"], 2), round(data["expectancy"], 2),
                      round(m["max_drawdown_pct"], 2), data["exits"], flush=True)
            report["pairs"][part+"_"+mode] = paired(*ledgers)
    (folder / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
