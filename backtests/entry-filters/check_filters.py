"""Validate feature cutoffs and ledgers independently of the filter wrappers."""
import csv
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from replay_filters import HERE, NEW, SPLIT, NAMES, replay, program, sha
from check_exits import verify


def independent_value(name, row, bars, i, state, prior_atr):
    b = bars[i]
    side, entry = {"buy":1,"sell":-1}[row["side"]], float(row["limit"])
    close, atr = b["close"], state["atr"]
    if name == "activity":
        volumes = sorted(x["tick_volume"] for x in bars[i-20:i])
        typical = (volumes[9]+volumes[10])/2
        return b["tick_volume"]/typical if typical else None, b["tick_volume"]*2 < typical
    if name == "alignment":
        gap = side*(state["smart_slow"]-state["smart_trend"])
        return gap, gap <= 0
    if name == "efficiency":
        delta = np.diff([x["close"] for x in bars[i-12:i+1]])
        travel = abs(delta).sum()
        value = abs(delta.sum())/travel if travel else 0
        return value, value < .2
    if name == "stretch":
        dist = side*(close-state["smart_fast"])
        return dist/atr, dist > 1.5*atr
    if name == "shock":
        hi, lo, last = b["high"], b["low"], bars[i-1]["close"]
        tr = max(hi-lo, abs(hi-last), abs(lo-last))
        return tr/prior_atr if prior_atr else None, tr > 2*prior_atr
    assert name == "room"
    extremes = [(x["time"], x["low"] if side==1 else x["high"]) for x in bars[i-7:i+1]]
    distance = max(side*(entry-x) for t,x in extremes if t>int(row["peak"]))
    risk = max(distance+.2*atr,.5*atr)
    caps = [3*risk]
    for direction,low,high,_ in state["smart_zones"]:
        if direction == -side and (high>=entry if side==1 else low<=entry):
            caps.append(side*((low if side==1 else high)-entry)-.05*atr)
    obstacle = state["lux_levels"].get(side)
    if obstacle is not None and side*(obstacle-close)>=0:
        caps.append(side*(obstacle-entry)-.05*atr)
    net = min(caps)-.30
    return net/risk, net<2*risk


def verify_decisions(folder, report, bars, cursor, split):
    path = folder/"decisions.csv"
    assert sha(path.read_text(encoding="utf8")) == report["decisions_sha256"]
    grouped = defaultdict(list)
    accepted = set()
    with path.open(encoding="utf8") as stream:
        for row in csv.DictReader(stream):
            grouped[int(row["decision_ms"])//1000-900].append(row)
    for start,stop in ((cursor,split),(split,len(bars))):
        if start>=stop:
            continue
        p = program.Program(NEW.read_text(encoding="utf8"),"strategy",{})
        for i in range(start-600,stop):
            prior_atr = p.state.get("atr")
            p.bar(bars[i],{},capture=False)
            if i < start:
                continue
            for r in grouped.pop(bars[i]["time"],[]):
                assert r["bar"] == replay.iso(bars[i]["time"])
                name = r["run"].split("_")[1]
                value,veto = independent_value(name,r,bars,i,p.state,prior_atr)
                assert (not r["value"] if value is None else abs(float(r["value"])-value)<1e-8), (r,value)
                assert bool(int(r["veto"])) == veto, r
                if not veto and not int(r["occupied"]):
                    accepted.add((r["run"],r["bar"],r["side"],float(r["limit"])))
    assert not grouped
    assert len(accepted) == sum(v["plans"] for k,v in report["runs"].items() if "_current_" not in k)
    return accepted


def intervals(base, trial):
    # Paired exit-month blocks, with December partial. Descriptive, no selection correction.
    matrix = np.zeros((6,2,3))
    for j,rows in enumerate((base,trial)):
        for r in rows:
            month = datetime.fromtimestamp(int(r["exit_ms"])/1000, UTC).month
            matrix[month-7,j] += [1, int(r["reason"]!="stop"), float(r["net"])]
    result = {}
    for length in (1,2):
        starts = np.random.default_rng(915).integers(0,6,(10000,6//length))
        totals = matrix[(starts[...,None]+np.arange(length))%6].sum(axis=(1,2))
        totals[:,:,1] /= totals[:,:,0]
        delta = totals[:,1,1:] - totals[:,0,1:]
        result[length] = np.quantile(delta,[.025,.975],axis=0).tolist()
    return result


def main():
    folder = HERE/str(replay.YEAR)
    data = json.loads((folder/"results.json").read_text(encoding="utf8"))
    assert sha(NEW.read_text(encoding="utf8")) == data["hashes"]["current"]
    rates,bars,first = replay.load_history()
    split = int(np.searchsorted(rates["time"],SPLIT))
    accepted = verify_decisions(folder,data,bars,first,split)
    tasks, checks, evaluation = [], {}, {}
    for key, run in data["runs"].items():
        path = folder/(key+".csv")
        assert sha(path.read_text(encoding="utf8")) == run["ledger"]
        with path.open(encoding="utf8") as f:
            rows = list(csv.DictReader(f))
        if key.startswith("eval_") and key.endswith("_research_stress"):
            evaluation[key.split("_")[1]] = rows
        if "_current_" not in key:
            for r in rows:
                assert (key,r["bar"],r["side"],float(r["limit"])) in accepted
        assert abs(sum(float(r["net"]) for r in rows)-run["metrics"]["net_return"]) < 1e-6
        tasks.extend((int(r["entry_ms"]),key,r) for r in rows)
        checks[key] = Counter()
    ends = (rates["time"]+900)*1000
    for _,key,r in sorted(tasks,key=lambda task:task[0]):
        _,hit = verify(r,key,{},ends)
        checks[key].update(rows=1, reached_tp1=hit)
    for key, counts in checks.items():
        run = data["runs"][key]
        assert counts["rows"] == run["metrics"]["trade_count"]
        assert run["first_R"] in (None,counts["reached_tp1"])
    if evaluation:
        checks["delta_1R_fraction_net_USD_95pct"] = {k:intervals(evaluation["current"],evaluation[k]) for k in NAMES[1:]}
    checks["script_sha256"] = sha(Path(__file__).read_text(encoding="utf8"))
    (folder/"checks.json").write_text(json.dumps(checks,indent=2)+"\n",encoding="utf8")
    print(replay.YEAR,len(tasks),"closed trades,",len(accepted),"accepted filtered plans checked")


if __name__ == "__main__":
    main()
