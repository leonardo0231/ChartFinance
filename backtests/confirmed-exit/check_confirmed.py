"""Rebuild the decision marks and both confirmation paths independently."""
import csv
import json
from collections import Counter
from pathlib import Path

import numpy as np

from replay_confirmed import HERE, NEW, SPLIT, sha, program, replay
from check_exits import verify, window


def observations(bars):
    p = program.Program(NEW.read_text(encoding="utf8"), "strategy", {})
    table = {1:{}, -1:{}}
    for i, b in enumerate(bars):
        p.bar(b, {}, capture=False)
        if i < 600:
            continue
        for direction in table:
            state = p.state
            event = state.get("broken")
            swing = bool(event and event.time == b["time"] and event.side != direction)
            through = direction*(b["close"] - state["smart_slow"]) < 0
            aligned = (direction*(state["smart_fast"] - state["smart_slow"]) > 0
                       and direction*(b["close"] - state["smart_trend"]) > 0)
            adverse = direction*(b["close"] - b["open"]) < -1.25*state["atr"]
            table[direction][(b["time"]+900)*1000] = (swing, through, through or not aligned or adverse)
    return table, np.array(list(table[1]))


def audit(key, row, table, ends, logged):
    side = 1 if row["side"] == "buy" else -1
    start, end = int(row["entry_ms"]), int(row["exit_ms"])
    lo, hi = np.searchsorted(ends, [start, end], side="right")
    expected = {side:{}}
    if "_review_" in key:
        times, bid, ask = window(start, end)
        prev_weak, prev_through, previous = False, False, None
        for t in ends[lo:hi]:
            r = logged.pop((key,start,t))
            j = np.searchsorted(times, t) - 1
            assert j >= 0 and times[j] == int(r["mark_ms"]) and bid[j] == float(r["bid"]) and ask[j] == float(r["ask"])
            net = 10*side*((bid[j] if side>0 else ask[j])-float(row["entry"]))
            net = round(net - (1.20 if key.endswith("stress") else 0), 8)
            assert abs(net-float(r["liquidation_net"])) < 1e-7
            broken, through, weak = table[side][t]
            assert int(r["weak"]) == weak and int(r["through"]) == through
            cause = None
            if broken:
                cause = ("profit" if net > 0 else "nonprofit") + " | opposing break"
            elif previous == t-900000:
                if net <= 0 and prev_weak and weak:
                    cause = "nonprofit | two weak closes"
                if net > 0 and prev_through and through:
                    cause = "profit | two EMA55 closes"
            assert r["veto"] == (cause or "")
            expected[side][t] = cause
            previous, prev_weak, prev_through = t, weak, through
    return verify(row, key, expected, ends)


def main():
    folder = HERE/str(replay.YEAR)
    report = json.loads((folder/"results.json").read_text(encoding="utf8"))
    assert report["hashes"]["current"] == sha(NEW.read_text(encoding="utf8"))
    path = folder/"observations.csv"
    assert sha(path.read_text(encoding="utf8")) == report["observations_sha256"]
    with path.open(encoding="utf8") as f:
        logged = {(r["run"], int(r["entry_ms"]), int(r["decision_ms"])):r for r in csv.DictReader(f)}
    rates, bars, first = replay.load_history()
    split = int(np.searchsorted(rates["time"], SPLIT))
    tasks, out, tables = [], {}, {}
    for key, metrics in report["runs"].items():
        path = folder/(key+".csv")
        assert sha(path.read_text(encoding="utf8")) == metrics["ledger"]
        with path.open(encoding="utf8") as f:
            tasks.extend((int(r["entry_ms"]),key,r) for r in csv.DictReader(f))
        out[key] = Counter()
    count = len(logged)
    for _, key, r in sorted(tasks, key=lambda x:x[0]):
        part = key.split("_")[0]
        if part not in tables:
            tables[part] = observations(bars[first-600:split] if part=="dev" else bars[split-600:])
        n, hit = audit(key, r, *tables[part], logged)
        out[key].update(rows=1, bars=n, market_exits=int(r["reason"]=="close"), reached_tp1=hit)
    assert not logged
    for key, checks in out.items():
        assert checks["rows"] == report["runs"][key]["metrics"]["trade_count"]
        assert checks["bars"] == report["runs"][key]["reviews"]
    if replay.YEAR == 2026:
        for mode in ("research_stress", "fixed_stress"):
            months = report["pairs"]["eval_"+mode]["exit_month_current_review"]
            diff = np.array([months[m][1]-months[m][0] for m in sorted(months)])
            for length in (1, 2):
                starts = np.random.default_rng(915).integers(0, 6, (10000, 6//length))
                sums = diff[(starts[..., None]+np.arange(length)) % 6].sum(axis=(1,2))
                out[f"{mode}_net_delta_95pct_block_{length}"] = np.quantile(sums, [.025,.975]).tolist()
    out["script_hash"] = sha(Path(__file__).read_text(encoding="utf8"))
    (folder/"checks.json").write_text(json.dumps(out, indent=2)+"\n", encoding="utf8")
    print(replay.YEAR, len(tasks), "trades and", count, "review marks verified")


if __name__ == "__main__":
    main()
