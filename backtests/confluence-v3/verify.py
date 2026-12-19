"""Verify first executable touch, rolling-window signal and one-hour direction independently."""
import csv
from collections import Counter
from datetime import UTC, datetime
from functools import lru_cache

from replay import CACHE, FILES, HERE, YEAR, load_history, np
from chartfinance.research.program import Program
from chartfinance.research.worker import evaluate

WEEKS = sorted(CACHE.glob("*.npz"))
STARTS = [int(datetime.strptime(p.stem, "%Y%m%d").replace(tzinfo=UTC).timestamp()) for p in WEEKS]


@lru_cache(maxsize=2)
def week(i):
    with np.load(WEEKS[i]) as archive:
        return tuple(archive[key] for key in ("time", "bid", "ask"))


def window(start, end):
    parts = []
    for i, t in enumerate(STARTS):
        if (t + 604800) * 1000 <= start or t * 1000 > end:
            continue
        times, bid, ask = week(i)
        lo, hi = np.searchsorted(times, [start, end + 1])
        parts.append((times[lo:hi], bid[lo:hi], ask[lo:hi]))
    return tuple(np.concatenate(blocks) for blocks in zip(*parts))


def check(key, rates, bars, *, root=HERE, source_path=None, parameters=None):
    folder = root / str(YEAR)
    source = (source_path or FILES[key]).read_text(encoding="utf8")
    with (folder / (key + "_base.csv")).open(encoding="utf8") as f:
        records = list(csv.DictReader(f))
    stats = Counter()
    results = []
    previous = None
    for row in records:
        stamp = int(datetime.fromisoformat(row["bar"]).replace(tzinfo=UTC).timestamp())
        i = np.searchsorted(rates["time"], stamp)
        p = Program(source, "strategy", parameters or {})
        out = evaluate(p, dict(bars=bars[i-601:i+1], signal_time=stamp,
                               portfolio={"positions": [], "last_limit_fill_signal_time": previous}))
        previous = stamp
        limit, fill, sl = (float(row[k]) for k in ("limit", "fill", "sl"))
        same = any(s["side"] == row["side"] and s.get("limit") == limit for s in out["signals"])
        stats["matched_602"] += int(same)
        sign = 1 if row["side"] == "buy" else -1
        entry = int(row["entry_ms"])
        end = entry + 3600000
        times, bid, ask = window((stamp + 900)*1000, end)
        prices, marks = (ask, bid) if sign == 1 else (bid, ask)
        j = int(np.flatnonzero(sign*(prices-limit) <= 0)[0])
        assert j > 0 and times[j] == entry and prices[j] == fill and entry < (stamp+13*900)*1000
        stats["first_touch"] += 1
        final = None
        if end - times[-1] <= 10000:
            final = round(sign * (marks[-1] - fill) / abs(fill-sl), 5)
            stats["hour_observed"] += 1
            stats["hour_favorable"] += int(final > 0)
        results.append(dict(bar=row["bar"], same_602=same, first_touch=True, hour_R=final))
    with (folder / (key + "_checks.csv")).open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=results[0])
        writer.writeheader()
        writer.writerows(results)
    print(YEAR, key, stats, flush=True)


if __name__ == "__main__":
    rates, bars, _ = load_history()
    for key in ("v2", "v3"):
        check(key, rates, bars)
