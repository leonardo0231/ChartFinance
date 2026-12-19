"""Audit the ledgers with independent raw-quote and closed-bar scans."""
import csv
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from compare_exits import HERE, NEW, SPLIT, replay, sha, program
from verify import window


def trigger_table(bars):
    # No overlay or position input. Derive vetoes independently of the candidate.
    p = program.Program(NEW.read_text(encoding="utf8"), "strategy", {})
    for b in bars[:600]:
        p.bar(b, {}, capture=False)
    flags = {1: {}, -1: {}}
    for b in bars[600:]:
        p.bar(b, {}, capture=False)
        state = p.state
        for side in (1, -1):
            adverse = state.get("breaks", {}).get(-side)
            if min(side*(state["smart_fast"] - state["smart_slow"]),
                   side*(b["close"] - state["smart_trend"])) <= 0:
                cause = "trend lost"
            elif side*(b["close"] - state["smart_slow"]) < 0:
                cause = "EMA55 crossed"
            elif adverse and adverse.time == b["time"]:
                cause = "opposite break"
            elif side*(b["close"] - b["open"]) < -1.25*state["atr"]:
                cause = "adverse body"
            else:
                cause = None
            flags[side][(b["time"]+900)*1000] = cause
    return flags


def verify(row, key, flags, ends):
    side = 1 if row["side"] == "buy" else -1
    entry, end = int(row["entry_ms"]), int(row["exit_ms"])
    fill, sl, tp1, tp = (float(row[k]) for k in ("entry", "sl", "tp1", "tp"))
    slip = .05 if key.endswith("stress") else 0
    trigger = int(row["review_ms"] or 0)
    lo, hi = np.searchsorted(ends, [entry, end], side="right")
    if "_review_" in key:
        first = next((t for t in ends[lo:hi] if flags[side][t]), 0)
        assert trigger == first and (not first or row["veto"] == flags[side][first])
    else:
        assert not trigger
    submitted = (int(datetime.fromisoformat(row["bar"]).replace(tzinfo=UTC).timestamp()) + 900)*1000
    times, bid, ask = window(submitted, end)
    quote, mark = (ask, bid) if side == 1 else (bid, ask)
    limit = float(row["limit"])
    j = np.flatnonzero(side*(quote-limit) <= 0)[0]
    assert j > 0 and times[j] == entry < submitted + 12*900000
    assert abs(min(side*limit, side*quote[j]+slip)-side*fill) < 1e-7
    marks = mark[j:]
    hit = side*(marks-tp1) >= 0
    protected = np.r_[False, np.maximum.accumulate(hit[:-1])] & ("_research_" in key)
    stops = np.where(protected, fill, sl)
    due = times[j:] >= trigger if trigger else False
    k = np.flatnonzero((side*(marks-stops) <= 0) | (side*(marks-tp) >= 0) | due)[0]
    if side*(marks[k]-stops[k]) <= 0:
        reason = "breakeven" if protected[k] else "stop"
    else:
        reason = "target" if side*(marks[k]-tp) >= 0 else "close"
    price = marks[k] if reason == "target" else marks[k]-side*slip
    assert reason == row["reason"] and times[j+k] == end and abs(price-float(row["exit"])) < 1e-7
    assert abs(side*(price-fill)*10 - (.7 if slip else 0) - float(row["net"])) < 1e-6
    return int(hi-lo), int(hit[:k+1].any() and side*(fill-sl) > 0)


def main():
    folder = HERE / str(replay.YEAR)
    report = json.loads((folder / "results.json").read_text())
    assert sha(NEW.read_text(encoding="utf8")) == report["hashes"]["current"]
    rates, bars, first = replay.load_history()
    split = int(np.searchsorted(rates["time"], SPLIT))
    tasks, out = [], {}
    for key, metrics in report["runs"].items():
        path = folder / (key+".csv")
        assert sha(path.read_text(encoding="utf8")) == metrics["ledger"]
        with path.open(encoding="utf8") as f:
            tasks.extend((int(r["entry_ms"]), key, r) for r in csv.DictReader(f))
        out[key] = Counter()
    tables = {}
    for _, key, row in sorted(tasks, key=lambda r:r[0]):
        part = key.split("_")[0]
        if part not in tables:
            flags = trigger_table(bars[first-600:split] if part == "dev" else bars[split-600:])
            tables[part] = (flags, np.array(list(flags[1])))
        count, hit = verify(row, key, *tables[part])
        out[key].update(rows=1, bars=count, market_exits=int(row["reason"]=="close"), reached_tp1=hit)
    for key, checks in out.items():
        assert checks["bars"] == report["runs"][key]["reviews"]
        assert checks["rows"] == report["runs"][key]["metrics"]["trade_count"]
    if replay.YEAR == 2026:
        # Paired exit-month net PnL difference, six months, December partial.
        for mode in ("research_stress", "fixed_stress"):
            monthly = report["pairs"]["eval_"+mode]["exit_month_current_review"]
            diff = np.array([monthly[m][1]-monthly[m][0] for m in sorted(monthly)])
            for length in (1, 2):
                starts = np.random.default_rng(915).integers(0, 6, (10000, 6//length))
                sums = diff[(starts[..., None]+np.arange(length)) % 6].sum(axis=(1,2))
                out[f"{mode}_net_delta_95pct_block_{length}"] = np.quantile(sums, [.025,.975]).tolist()
    out["script_sha256"] = sha(Path(__file__).read_text(encoding="utf8"))
    (folder/"checks.json").write_text(json.dumps(out, indent=2)+"\n", encoding="utf8")
    print(replay.YEAR, len(tasks), "trade paths verified")


if __name__ == "__main__":
    main()
