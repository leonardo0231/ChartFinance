"""Reconcile monthly entries, compare scenarios and resample paired exit months."""
import csv
import json
import sys
from datetime import datetime, UTC
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "confluence-v3"))
from summarize import YEARS, read, summarize


def write(name, rows):
    with (HERE / name).open("w", newline="", encoding="utf8") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def load(key):
    result = []
    for year in YEARS:
        folder = HERE / year
        records = read(folder / (key + "_base.csv"))
        checks = read(folder / (key + "_checks.csv"))
        for row, check in zip(records, checks, strict=True):
            assert row["bar"] == check["bar"] and check["first_touch"] == "True"
            month = datetime.fromtimestamp(int(row["exit_ms"])/1000, UTC).strftime("%Y-%m")
            result.append(dict(month=month, **row, hour=check["hour_R"], match=check["same_602"]))
        if year == "2026":
            restarted = read(folder / (key + "_july.csv"))
            # A fresh warmup can move an unrounded target by a fraction of a tick.
            later = [t for t in records if t["bar"] >= "2026-07-01"]
            for fresh, original in zip(restarted, later, strict=True):
                assert abs(float(fresh.pop("tp")) - float(original.pop("tp"))) < .00001
                assert fresh == original and fresh["bar"][:7] >= "2026-07"
            assert all((t["bar"] >= "2026-07-01") == (t["month"] >= "2026-07") for t in result)
    return result


def metrics(trades):
    hours = [float(t["hour"]) for t in trades if t["hour"]]
    return dict(fills=len(trades), first_R=sum(t["reason"] != "stop" for t in trades),
                targets=sum(t["reason"] == "target" for t in trades),
                hour_up=sum(v > 0 for v in hours), hour_n=len(hours),
                rolling_matches=sum(t["match"] == "True" for t in trades),
                usd=round(sum(float(t["pnl"]) for t in trades), 2))


def intervals(rows):
    # Draw the same month indices for both versions, preserving within-month dependence.
    idx = np.random.default_rng(426).integers(0, len(rows), size=(20000, len(rows)))
    def totals(key):
        return np.array([r[key] for r in rows])[idx].sum(axis=1)

    def samples(key):
        return dict(net_usd=totals(key + "_usd"),
                    first_R_pp=100 * totals(key + "_first_R") / totals(key + "_fills"),
                    hour_pp=100 * totals(key + "_hour_up") / totals(key + "_hour_n"))

    left, right = samples("v3"), samples("v4")
    return {k: np.percentile(right[k] - left[k], [2.5, 97.5]).round(2).tolist() for k in left}


def main():
    summarize(HERE)
    data = {key: load(key) for key in ("v3", "v4")}
    months = sorted({t["month"] for trades in data.values() for t in trades})
    monthly = []
    for month in months:
        row = {"month": month}
        for key, trades in data.items():
            group = metrics([t for t in trades if t["month"] == month])
            row.update({key + "_" + k: v for k, v in group.items()})
        monthly.append(row)
    write("monthly.csv", monthly)
    groups = []
    for key, trades in data.items():
        for label, subset in [("all", trades), ("development", [t for t in trades if t["month"] < "2026-07"]),
                              ("restart", [t for t in trades if t["month"] >= "2026-07"]),
                              ("buy", [t for t in trades if t["side"] == "buy"]),
                              ("sell", [t for t in trades if t["side"] == "sell"])]:
            pnl = sorted(metrics([t for t in subset if t["month"] == m])["usd"]
                         for m in sorted({t["month"] for t in subset}))
            groups.append(dict(version=key, group=label, **metrics(subset), months=len(pnl),
                               positive=sum(v > 0 for v in pnl), median=round(float(np.median(pnl)), 2),
                               worst=pnl[0], excluding_top_two=round(sum(pnl[:-2]), 2)))
    write("groups.csv", groups)
    comparisons = []
    for label, late in (("development", False), ("restart", True)):
        ledgers = {key: {(t["bar"], t["side"], t["limit"]): t for t in trades
                         if (t["month"] >= "2026-07") == late} for key, trades in data.items()}
        common = ledgers["v3"].keys() & ledgers["v4"].keys()
        for key, ledger in ledgers.items():
            for group, ids in (("common", common), ("unique", ledger.keys() - common)):
                comparisons.append(dict(period=label, version=key, group=group,
                                        **metrics([ledger[i] for i in sorted(ids)])))
    write("matched.csv", comparisons)
    (HERE / "paired_month_intervals.json").write_text(json.dumps(intervals(monthly), indent=2) + "\n")


if __name__ == "__main__":
    main()
