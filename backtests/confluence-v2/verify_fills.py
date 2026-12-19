"""Independent price and time checks on the primary replay's filled orders."""
import csv
from datetime import datetime, UTC

import numpy as np
from compare import CACHE, HERE, SOURCE, YEAR, Program
from chartfinance.research.worker import evaluate


def epoch(value):
    return int(datetime.fromisoformat(value).replace(tzinfo=UTC).timestamp())


def main():
    rates = np.load(CACHE / "bars.npy")
    prefix = "2025_" if YEAR == 2025 else ""
    paths = sorted(CACHE.glob("*.npz"))
    starts = [int(datetime.strptime(p.stem, "%Y%m%d").replace(tzinfo=UTC).timestamp()) for p in paths]
    source = SOURCE["revised"].read_text(encoding="utf-8")
    with (HERE / (prefix + "revised_full.csv")).open(encoding="utf-8") as f:
        records = list(csv.DictReader(f))
    for trade in records:
        t = epoch(trade["bar"])
        i = int(np.searchsorted(rates["time"], t))
        bars = [{k: v[k].item() for k in ("time", "open", "high", "low", "close", "tick_volume", "real_volume")}
                for v in rates[i-601:i+1]]
        result = evaluate(Program(source, "strategy"), dict(bars=bars, signal_time=t,
                          portfolio={"positions": [], "last_limit_fill_signal_time": None}))
        plan, = result["signals"]
        assert plan["side"] == trade["side"] and plan["limit"] == float(trade["limit"])
        start, end = t + 900, epoch(trade["entry_time"]) + 3600
        parts = []
        for path, week in zip(paths, starts):
            if week > end or week + 604800 <= start:
                continue
            with np.load(path) as data:
                times = data["time"]
                lo, hi = np.searchsorted(times, [start * 1000, (end + 1) * 1000])
                parts.append((times[lo:hi], data["bid"][lo:hi], data["ask"][lo:hi]))
        times, bid, ask = (np.concatenate(blocks) for blocks in zip(*parts))
        side = 1 if trade["side"] == "buy" else -1
        entry, mark = (ask, bid) if side == 1 else (bid, ask)
        j = np.flatnonzero(side * (entry - plan["limit"]) <= 0)[0]
        assert j > 0 and times[j] < plan["expires_at"] * 1000
        assert times[j] // 1000 == epoch(trade["entry_time"]) and entry[j] == float(trade["fill"])
        k = np.searchsorted(times, times[j] + 3600000, side="right")
        assert times[k-1] >= times[j] + 3590000
        movement = side * (mark[j:k] - entry[j]) / abs(entry[j] - plan["sl"])
        print(trade["bar"], "first touch verified, 1h favorable/adverse/last in R",
              *(round(v, 3) for v in (movement.max(), movement.min(), movement[-1])))


if __name__ == "__main__":
    main()
