"""Offline comparison. Execute with CF_REPLAY_YEAR=2025 then 2026."""
import csv
import json
import sys
from pathlib import Path

import numpy as np

from filters import FILTERS, variant

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "exit-review"
sys.path.insert(0, str(PRIOR))
from compare_exits import ExitReplay, NEW, SPLIT, replay, sha, simulator, program

NAMES = ("current", *FILTERS)
MODES = ("research_stress", "research_base", "fixed_stress")


class FilterReplay(ExitReplay):
    def __init__(self, *args):
        super().__init__(*args)
        self.checks = []

    def step(self, bar, *quotes):
        super().step(bar, *quotes)
        check = self.program.state.get("filter_check")
        if check and check[0] == bar["time"]:
            t, side, limit, value, veto, occupied = check
            if veto:
                assert not self.program.state.get("candidate") and not self.program.state.get("plan")
            self.checks.append(dict(run=self.name, bar=replay.iso(t), decision_ms=(t+900)*1000,
                                    side="buy" if side > 0 else "sell", peak=self.program.state["attempted"][1],
                                    limit=limit, value=value, veto=int(veto), occupied=int(occupied)))


def pooled(parts, name):
    data = [p["dev_"+name+"_research_stress"] for p in parts]
    count = sum(d["metrics"]["trade_count"] for d in data)
    net = sum(d["metrics"]["net_return"] for d in data)
    hits = sum(d["first_R"] for d in data)
    return dict(count=count, net=net, expectancy=net/count, rate=hits/count,
                drawdown=max(d["metrics"]["max_drawdown_pct"] for d in data))


def passes(x, base):
    return (x["count"] >= .9*base["count"] and x["rate"] > base["rate"]
            and x["net"] > base["net"] and x["expectancy"] > max(0, base["expectancy"])
            and x["drawdown"] <= base["drawdown"])


def select_dev(parts):
    scores = {k:pooled(parts,k) for k in NAMES}
    base = scores["current"]
    allowed = [k for k in FILTERS if passes(scores[k],base)]
    pool = allowed or [k for k in FILTERS if scores[k]["count"] >= .9*base["count"]]
    ranked = sorted(pool, key=lambda k:(-scores[k]["rate"], -scores[k]["net"], k))
    return dict(scores=scores, qualified=allowed, selected=ranked[0] if ranked else None)


def difference(original, filtered):
    def index(rows):
        return {(r["bar"],r["side"],r["entry_ms"],r["entry"]):r for r in rows}
    a,b = index(original),index(filtered)
    shared = a.keys() & b.keys()
    assert all(a[k] == b[k] for k in shared)
    removed = [a[k] for k in a.keys()-shared]
    added = [b[k] for k in b.keys()-shared]
    return dict(shared=len(shared), removed=len(removed), added=len(added),
                avoided_stops=sum(r["reason"] == "stop" for r in removed),
                foregone_targets=sum(r["reason"] == "target" for r in removed),
                removed_net=round(sum(r["net"] for r in removed), 2),
                added_net=round(sum(r["net"] for r in added), 2))


def main():
    folder = HERE/str(replay.YEAR)
    folder.mkdir(exist_ok=True)
    prior = json.loads((PRIOR/str(replay.YEAR)/"results.json").read_text(encoding="utf8"))
    source = NEW.read_text(encoding="utf8")
    assert sha(source) == prior["hashes"]["current"]
    sources = {name:variant(source,name) for name in NAMES}
    files = [Path(__file__), HERE/"protocol.md", HERE/"filters.py", PRIOR/"compare_exits.py",
             Path(program.__file__), Path(simulator.__file__), Path(replay.__file__), replay.PREV/"compare.py"]
    report = dict(hashes={k:sha(v) for k,v in sources.items()}, python=sys.version, numpy=np.__version__,
                  code={p.name:sha(p.read_text(encoding="utf8")) for p in files}, runs={})
    rates, bars, cursor = replay.load_history()
    assert np.all(np.diff(rates["time"])>0) and np.all(rates["time"]%900==0)
    active, observations = [], []

    def finish():
        baseline = {}
        for run in active:
            part, name, mode = run.name.split("_",2)
            data, rows = run.save(folder)
            if name == "current":
                assert data == prior["runs"][run.name]
                baseline[mode] = rows
            assert all((r["exit_ms"] < SPLIT*1000 if part == "dev" else r["entry_ms"] >= SPLIT*1000)
                       for r in rows)
            data["first_R"] = None if run.fixed else sum(r["reason"] != "stop" for r in rows)
            data["veto_flat"] = sum(r["veto"] and not r["occupied"] for r in run.checks)
            data["veto_occupied"] = sum(r["veto"] and r["occupied"] for r in run.checks)
            data["difference"] = difference(baseline[mode],rows)
            observations.extend(run.checks)
            report["runs"][run.name] = data
            if mode == "research_stress":
                print(replay.YEAR,run.name,len(rows),data["first_R"], round(data["metrics"]["net_return"],2),
                      round(data["metrics"]["max_drawdown_pct"],2),flush=True)
        active.clear()

    def start(t, i):
        if active and active[0].name.startswith("dev") and t >= SPLIT:
            finish()
            earlier = json.loads((HERE/"2025/results.json").read_text(encoding="utf8"))
            assert earlier["hashes"] == report["hashes"] and earlier["code"] == report["code"]
            report["selection"] = select_dev([earlier["runs"],report["runs"]])
            print("Development choice", report["selection"]["selected"], report["selection"]["qualified"],flush=True)
        if not active:
            part = "eval" if t >= SPLIT else "dev"
            for mode in MODES:
                for name, text in sources.items():
                    active.append(FilterReplay(f"{part}_{name}_{mode}",text,bars[i-600:i],mode=="fixed_stress"))
            report.update(settings=[active[0].sim.settings,active[len(NAMES)].sim.settings],
                          instrument=active[0].sim.instrument, parameters=dict(active[0].program.parameters))

    digest, stats = replay.replay_history(rates,bars,cursor,active,[],start)
    assert digest == prior["history_sha256"] and stats == prior["coverage"]
    finish()
    path = folder/"decisions.csv"
    with path.open("w",newline="",encoding="utf8") as f:
        writer = csv.DictWriter(f,fieldnames=observations[0])
        writer.writeheader()
        writer.writerows(observations)
    report.update(history_sha256=digest, coverage=stats, decisions_sha256=sha(path.read_text(encoding="utf8")))
    (folder/"results.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf8")


if __name__ == "__main__":
    main()
