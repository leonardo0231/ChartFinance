"""Check primary exits directly against quotes, without the simulator or its event scanner."""
import csv
from collections import defaultdict
from datetime import datetime, UTC

from verify import HERE, YEAR, np, window


def check(key, *, root=HERE):
    folder = root / str(YEAR)
    with (folder / (key + "_base.csv")).open(encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    groups = defaultdict(list)
    for r in rows:
        entry_ms, exit_ms = int(r["entry_ms"]), int(r["exit_ms"])
        ts, bids, asks = window(entry_ms, exit_ms)
        sign = 1 if r["side"] == "buy" else -1
        fill, stop, target = (float(r[k]) for k in ("fill", "sl", "tp"))
        prices, marks = (asks, bids) if sign == 1 else (bids, asks)
        j = np.flatnonzero(prices == fill)[0]
        assert ts[j] == entry_ms
        marks = marks[j:]
        tp1 = fill + sign * abs(fill - stop)
        # Move the stop only on quotes following the first favorable 1R observation.
        protected = np.r_[False, np.maximum.accumulate(sign * (marks[:-1] - tp1) >= 0)]
        sl = np.where(protected, fill, stop)
        k = np.flatnonzero((sign * (marks - sl) <= 0) | (sign * (marks - target) >= 0))[0]
        assert ts[j+k] == exit_ms and marks[k] == float(r["exit"])
        reason = "target" if sign*(marks[k]-target) >= 0 else "breakeven" if protected[k] else "stop"
        assert r["reason"] == reason
        pnl = sign * (marks[k]-fill) * 10
        assert abs(pnl-float(r["pnl"])) < 1e-6
        month = datetime.fromtimestamp(exit_ms/1000, UTC).strftime("%Y-%m")
        groups[month].append((pnl, reason))
    with (folder / (key + "_monthly.csv")).open("w", newline="", encoding="utf8") as f:
        writer = csv.writer(f)
        writer.writerow(["exit_month","trades","reached_1R","targets","net_usd"])
        for month, trades in groups.items():
            writer.writerow([month, len(trades), sum(r!="stop" for _,r in trades),
                             sum(r=="target" for _,r in trades), round(sum(v for v,_ in trades), 2)])
    print(YEAR, key, len(rows), "exits verified")


if __name__ == "__main__":
    for key in ("v2","v3"):
        check(key)
