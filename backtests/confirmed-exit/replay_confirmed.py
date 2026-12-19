"""Offline comparison using the prior review's execution and ledger implementation."""
import csv
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "exit-review"
sys.path.insert(0, str(PREVIOUS))
import compare_exits as comparison
from compare_exits import NEW, SPLIT, replay, sha, simulator, program
from marks import MarkedSimulation


class ConfirmedReplay(comparison.ExitReplay):
    simulation_type = MarkedSimulation

    def __init__(self, *args):
        super().__init__(*args)
        self.observations = []

    def step(self, bar, *quotes):
        super().step(bar, *quotes)
        pos = self.sim.position
        if pos and "_review_" in self.name:
            stamp = (bar["time"]+900)*1000
            assert pos["entry_time_msc"] <= int(quotes[0][-1]) < stamp
            key = pos["signal_time"]
            _, side, observed, weak, through = self.program.state["exit_observation"]
            assert observed == bar["time"] and side == pos["direction"]
            self.observations.append(dict(run=self.name, signal=replay.iso(key), entry_ms=pos["entry_time_msc"],
                decision_ms=stamp, mark_ms=int(quotes[0][-1]), bid=self.sim.last_bid, ask=self.sim.last_ask,
                liquidation_net=self.sim.portfolio()["liquidation_pnl"], weak=int(weak), through=int(through),
                veto=self.decisions.get(key, {}).get("reason", "")))


def main():
    folder = HERE / str(replay.YEAR)
    folder.mkdir(exist_ok=True)
    prior = json.loads((PREVIOUS / str(replay.YEAR) / "results.json").read_text(encoding="utf8"))
    source = NEW.read_text(encoding="utf8")
    assert sha(source) == prior["hashes"]["current"]
    overlay = (HERE/"confirmed_rule.py").read_text(encoding="utf8")
    texts = {"current":source, "review":source+"\n"+overlay}
    rates, bars, first = replay.load_history()
    assert np.all(np.diff(rates["time"]) > 0) and np.all(rates["time"]%900 == 0)
    active, groups = [], {}

    def start(t, i):
        part = "eval" if t >= SPLIT else "dev"
        if part in groups:
            return
        active.clear()
        groups[part] = {}
        for mode in ("research_stress", "research_base", "fixed_stress"):
            pair = [ConfirmedReplay(f"{part}_{k}_{mode}", text, bars[i-600:i], mode.startswith("fixed"))
                    for k, text in texts.items()]
            groups[part][mode] = pair
            active.extend(pair)

    digest, stats = replay.replay_history(rates, bars, first, active, [], start)
    assert digest == prior["history_sha256"] and stats == prior["coverage"]
    files = [Path(__file__), HERE/"confirmed_rule.py", HERE/"marks.py", HERE/"protocol.md", Path(comparison.__file__),
             Path(replay.__file__), replay.PREV/"compare.py", Path(program.__file__), Path(simulator.__file__)]
    report = dict(history_sha256=digest, coverage=stats, hashes={k:sha(s) for k,s in texts.items()},
                  code={f.name:sha(f.read_text(encoding="utf8")) for f in files},
                  settings=[active[i].sim.settings for i in (0,2)], parameters=dict(active[0].program.parameters),
                  instrument=active[0].sim.instrument, python=sys.version, numpy=np.__version__, runs={}, pairs={})
    observations = []
    for part, modes in groups.items():
        for mode, pair in modes.items():
            ledgers = []
            for run in pair:
                data, rows = run.save(folder)
                if run is pair[0]:
                    assert data == prior["runs"][run.name]
                assert all((r["entry_ms"] >= SPLIT*1000 if part == "eval" else r["exit_ms"] < SPLIT*1000)
                           for r in rows)
                ledgers.append(rows)
                report["runs"][run.name] = data
                observations.extend(run.observations)
                m = data["metrics"]
                print(replay.YEAR,run.name,len(rows),round(m["net_return"],2),round(data["expectancy"],2),
                      round(m["max_drawdown_pct"],2),data["vetoes"],flush=True)
            report["pairs"][part+"_"+mode] = comparison.paired(*ledgers)
    audit = folder/"observations.csv"
    with audit.open("w",newline="",encoding="utf8") as f:
        writer = csv.DictWriter(f,fieldnames=observations[0])
        writer.writeheader()
        writer.writerows(observations)
    report["observations_sha256"] = sha(audit.read_text(encoding="utf8"))
    (folder/"results.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n",encoding="utf8")


if __name__ == "__main__":
    main()
