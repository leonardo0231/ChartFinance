"""Reconcile the generated ledgers against raw quotes, without Simulation or fast_quotes."""
import csv
import json
from collections import defaultdict
from datetime import UTC, datetime

import numpy as np

from run import HERE, NEW, SPLIT, replay, sha
from verify import window
from chartfinance.research.program import Program
from chartfinance.research.worker import evaluate


def reconcile(row, stress):
    sign = 1 if row["side"] == "buy" else -1
    slip = .05 if stress else 0
    limit, fill, sl, tp = (float(row[k]) for k in ("limit", "fill", "sl", "tp"))
    decision, entry, exit_ms = (int(row[k]) for k in ("decision_ms", "entry_ms", "exit_ms"))
    times, bid, ask = window(decision, exit_ms)
    quote, mark = (ask, bid) if sign > 0 else (bid, ask)
    assert times[0] == int(row["first_ms"]) and bid[0] == float(row["bid"]) and ask[0] == float(row["ask"])
    j = np.flatnonzero(sign * (quote-limit) <= 0)[0]
    assert j > 0 and times[j] == entry and entry < decision + 12*900000
    assert abs(sign * fill - min(sign * limit, sign * quote[j] + slip)) < 1e-8
    marks = mark[j:]
    one_r = fill + (fill - sl)
    protected = np.r_[False, np.maximum.accumulate(sign * (marks[:-1]-one_r) >= 0)]
    stop = np.where(protected, fill, sl)
    k = np.flatnonzero((sign*(marks-stop) <= 0) | (sign*(marks-tp) >= 0))[0]
    assert times[j+k] == exit_ms
    reason = "target" if sign*(marks[k]-tp) >= 0 else "breakeven" if protected[k] else "stop"
    price = marks[k] if reason == "target" else marks[k] - sign*slip
    assert row["reason"] == reason and abs(price - float(row["exit"])) < 1e-8
    assert abs(sign*(price-fill)*10 - (.70 if stress else 0) - float(row["pnl"])) < 1e-6


def bootstrap(groups):
    # Paired exit-month resampling, one- and two-month circular blocks.
    data = np.array([groups[m] for m in sorted(groups)])
    rng = np.random.default_rng(915)
    res = {}
    for size in (1, 2):
        starts = rng.integers(0, len(data), (10000, (len(data)+size-1)//size))
        indices = ((starts[..., None] + np.arange(size)) % len(data)).reshape(10000, -1)[:, :len(data)]
        totals = data[indices].sum(axis=1)
        delta = totals[:, 1, 1:] / totals[:, 1, :1] - totals[:, 0, 1:] / totals[:, 0, :1]
        res[size] = np.quantile(delta, [.025, .975], axis=0).tolist()
    return res


def main():
    year = replay.YEAR
    folder = HERE / str(year)
    report = json.loads((folder / "results.json").read_text())
    source = NEW.read_text(encoding="utf8")
    assert sha(source) == report["hashes"]["fixed"]
    rates, bars, _ = replay.load_history()
    groups = defaultdict(lambda: [[0,0,0], [0,0,0]])
    tasks = []
    checks = {}
    for key, result in report["runs"].items():
        path = folder / (key + ".csv")
        assert sha(path.read_text(encoding="utf8")) == result["ledger_sha256"]
        with path.open(encoding="utf8") as f:
            rows = list(csv.DictReader(f))
        assert len({(r["side"], r["peak"]) for r in rows}) == len(rows)
        filled = [r for r in rows if r["exit_ms"]]
        tasks.extend((int(r["decision_ms"]), key, r) for r in filled)
        delays = [int(r["first_ms"])-int(r["decision_ms"]) for r in rows if r["first_ms"]]
        checks[key] = dict(closed=len(filled), first_ms_median=float(np.median(delays)),
                           first_ms_max=max(delays), late_first_quotes=sum(d >= 900000 for d in delays))
        for r in filled:
            if key.startswith("dev"):
                assert int(r["exit_ms"]) < SPLIT*1000
            else:
                assert int(r["decision_ms"]) >= SPLIT*1000
            if key in ("eval_fixed_stress", "eval_body_stress"):
                month = datetime.fromtimestamp(int(r["exit_ms"])/1000, UTC).strftime("%Y-%m")
                stats = groups[month][int("body" in key)]
                stats[0] += 1
                stats[1] += int(r["reason"] != "stop")
                stats[2] += float(r["pnl"])
        if key.endswith("fixed_stress"):
            mismatches = []
            for r in rows:
                stamp = int(r["decision_ms"])//1000 - 900
                i = np.searchsorted(rates["time"], stamp)
                assert rates["time"][i] == stamp
                p = Program(source, "strategy", {})
                out = evaluate(p, dict(bars=bars[i-601:i+1], signal_time=stamp, portfolio={"positions":[]}))
                if not any(s["side"] == r["side"] and s.get("limit") == float(r["limit"]) for s in out["signals"]):
                    mismatches.append(dict(bar=r["bar"], expected_limit=r["limit"], status=r["status"],
                                           signals=out["signals"]))
            checks[key]["rolling_602_differences"] = mismatches
    for _, key, r in sorted(tasks, key=lambda v:v[0]):
        reconcile(r, key.endswith("stress"))
    if groups:
        checks["exit_month_fixed_body_n_hits_net"] = groups
        checks["body_minus_fixed_95pct_hit_fraction_usd"] = bootstrap(groups)
    checks["checked"] = len(tasks)
    checks["script_hash"] = sha((HERE / "check.py").read_text(encoding="utf8"))
    (folder / "checks.json").write_text(json.dumps(checks, indent=2, allow_nan=False)+"\n", encoding="utf8")
    print(year, len(tasks), "first touches, exits and net PnL verified")


if __name__ == "__main__":
    main()
