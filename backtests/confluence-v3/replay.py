"""Compare the three shipped Confluence versions. Only reads existing local quote archives."""
import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / "confluence-v2"
sys.path.insert(0, str(PREV))
from compare import CACHE, START, YEAR, SOURCE, ROOT, Run, iso

FILES = {"v1": SOURCE["original"], "v2": SOURCE["revised"], "v3": HERE / "strategy.py"}


def first(mask):
    return int(mask.argmax()) if mask.any() else len(mask)


def fast_quotes(sim, times, bids, asks):
    """Scan every quote. Delegate all state transitions to Simulation.tick, including ties."""
    i = 0
    while i < len(times):
        order, pos = sim.limit_order, sim.position
        if sim.pending:
            j = i
        elif order:
            crossed = asks[i:] <= order["limit"] if order["side"] == "buy" else bids[i:] >= order["limit"]
            if "expires_at" in order:
                crossed |= times[i:] >= order["expires_at"] * 1000
            j = i + first(crossed)
        elif pos:
            sign = pos["direction"]
            mark = bids if sign == 1 else asks
            target = pos["tp"] if pos["tp1_done"] else pos["tp1"]
            crossed = ((mark[i:] <= pos["sl"]) | (mark[i:] >= target) if sign == 1 else
                       (mark[i:] >= pos["sl"]) | (mark[i:] <= target))
            j = i + first(crossed)
            if j > i:
                equity = sim.cash + (mark[i:j] - pos["entry_price"]) * sign * sim.contract * pos["volume"]
                peaks = np.maximum(sim.peak, np.maximum.accumulate(equity))
                dd = peaks - equity
                sim.max_drawdown = max(sim.max_drawdown, float(dd.max()))
                sim.max_drawdown_pct = max(sim.max_drawdown_pct, float((100 * dd / peaks).max()))
                sim.peak = float(peaks[-1])
        else:
            break
        if j == len(times):
            break
        sim.tick(dict(time_msc=int(times[j]), bid=float(bids[j]), ask=float(asks[j]), sequence=j))
        i = j + 1
    sim.last_bid, sim.last_ask = float(bids[-1]), float(asks[-1])


class Replay(Run):
    def __init__(self, name, source, history, *, parameters=None):
        super().__init__(name, source, history, name.endswith("_stress"), parameters=parameters)
        self.name = name
        assert self.program.on_tick is None

    def quotes(self, times, bids, asks):
        fast_quotes(self.sim, times, bids, asks)

    def summary(self, folder):
        sim = self.sim
        metrics = sim.result()["metrics"]
        filled = {s["signal_time"]: s for s in sim.signals if s["status"] == "filled"}
        exits = Counter(t["exit_reason"] for t in sim.trades)
        rows = []
        for t in sim.trades:
            s = filled[t["signal_time"]]
            sign = 1 if t["side"] == "buy" else -1
            assert t["entry_time_msc"] >= s["submitted_time_msc"]
            assert t["entry_time_msc"] < s.get("expires_at", float("inf")) * 1000
            assert sign * (t["entry_price"] - s["limit"]) <= 0
            gross = sign * (t["exit_price"] - t["entry_price"]) * 100 * .10
            assert abs(t["pnl"] - (gross - t["commission"] - t["swap"])) < 1e-7
            rows.append(dict(bar=iso(t["signal_time"]), side=t["side"], limit=s["limit"],
                             entry_ms=t["entry_time_msc"], fill=t["entry_price"], sl=s["fill_sl"], tp=s["fill_tp"],
                             exit_ms=t["exit_time_msc"], exit=t["exit_price"], reason=t["exit_reason"],
                             pnl=round(t["pnl"], 4), setup=s["reason"]))
        assert abs(sum(t["pnl"] for t in sim.trades) - metrics["realized_pnl"]) < 1e-6
        if rows:
            with (folder / (self.name + ".csv")).open("w", newline="", encoding="utf8") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0])
                writer.writeheader()
                writer.writerows(rows)
        n = len(rows)
        return {**metrics, "exits": dict(exits), "fills": len(filled),
                "orders": dict(Counter(s["status"] for s in sim.signals if "limit" in s)),
                "plans": sum("limit" in s for s in sim.signals),
                "first_R_pct": 100*(exits["target"]+exits["breakeven"])/n if n and not self.fixed else None,
                "worst": min((r["pnl"] for r in rows), default=None)}


def load_history():
    rates = np.load(CACHE / "bars.npy")
    bars = [{k: r[k].item() for k in ("time", "open", "high", "low", "close", "tick_volume", "real_volume")}
            for r in rates]
    return rates, bars, int(np.searchsorted(rates["time"], START.timestamp()))


def replay_history(rates, bars, cursor, runs, derived, on_bar=None):
    """Replay native and rebuilt bars, optionally starting additional runs before an interval."""
    fingerprint = hashlib.sha256(rates.tobytes())
    stats = Counter()
    for path in sorted(CACHE.glob("*.npz")):
        with np.load(path) as ticks:
            times, bids, asks = ticks["time"], ticks["bid"], ticks["ask"]
        for array in (times, bids, asks):
            fingerprint.update(array)
        assert np.all(np.isfinite(asks) & (bids > 0) & (asks >= bids)) and np.all(np.diff(times) >= 0)
        edges = np.r_[0, np.flatnonzero(np.diff(times // 900000)) + 1, len(times)]
        for lo, hi in zip(edges, edges[1:]):
            t = int(times[lo] // 900000 * 900)
            data = times[lo:hi], bids[lo:hi], asks[lo:hi]
            b = bars[cursor]
            assert b["time"] >= t
            bid = data[1]
            tickbar = dict(time=t, open=float(bid[0]), high=float(bid.max()), low=float(bid.min()),
                           close=float(bid[-1]), tick_volume=len(bid), real_volume=0)
            if on_bar is not None:
                on_bar(t, cursor)
            for run in derived:
                run.step(tickbar, *data)
            stats["ticks"] += len(bid)
            if b["time"] != t:
                stats["extra_intervals"] += 1
                for run in runs:
                    run.quotes(*data)
                continue
            for run in runs:
                run.step(b, *data)
            cursor += 1
            stats["bars"] += 1
    assert cursor == len(bars)
    return fingerprint.hexdigest(), dict(stats)


def main():
    folder = HERE / str(YEAR)
    folder.mkdir(exist_ok=True)
    sources = {name: path.read_text(encoding="utf8") for name, path in FILES.items()}
    rates, bars, cursor = load_history()
    history = bars[cursor-600:cursor]
    runs = [Replay(key + "_" + mode, source, history) for key, source in sources.items()
            for mode in ("base", "fixed", "stress")]
    derived = [Replay(key + "_rebuilt", source, history) for key, source in sources.items()]
    control = Replay("no_confirmation", sources["v3"] + """
def rejection(*args):
    return True

def reversal(*args):
    return False
""", history)
    runs.append(control)
    digest, stats = replay_history(rates, bars, cursor, runs, derived)
    prior = json.loads((PREV / ("2025_results.json" if YEAR == 2025 else "results.json")).read_text())
    assert digest == prior["history_sha256"]
    report = dict(history_sha256=digest, coverage=dict(stats),
                  source_sha256={k: hashlib.sha256(s.encode()).hexdigest() for k, s in sources.items()},
                  runs={r.name:r.summary(folder) for r in runs + derived})
    for name, m in report["runs"].items():
        print(name, m["plans"], m["fills"], round(m["net_return"],2), round(m["max_drawdown_pct"],2),
              m["exits"], m["first_R_pct"], m["profit_factor"])
        if name.startswith(("v1_", "v2_")):
            label = name.replace("v1_", "original_").replace("v2_", "revised_").replace("_base", "_full")
            old = prior["runs"][("2025_" if YEAR == 2025 else "") + label]
            for key in ("net_return", "max_drawdown_pct", "trade_count", "plans"):
                assert abs(old[key] - m[key]) < 1e-6, (name, key, m[key], old[key])
    (folder / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
