"""V3/V4 comparison using local historical quotes. No terminal connection."""
import hashlib
import json
import sys
from datetime import datetime, UTC
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "confluence-v3"
sys.path.insert(0, str(PREVIOUS))
import replay
import verify
import audit

SOURCES = {"v3": PREVIOUS / "strategy.py", "v4": HERE / "strategy.py"}
PARAMETERS = {"v3": {}, "v4": {"entry_version": "V4"}}
CHECK_START = int(datetime(2026, 7, 1, tzinfo=UTC).timestamp())


def main():
    folder = HERE / str(replay.YEAR)
    folder.mkdir(exist_ok=True)
    previous = json.loads((PREVIOUS / folder.name / "results.json").read_text())
    rates, bars, cursor = replay.load_history()
    sources = {name: p.read_text(encoding="utf8") for name, p in SOURCES.items()}
    hashes = {name: hashlib.sha256(source.encode()).hexdigest() for name, source in sources.items()}
    assert hashes["v3"] == previous["source_sha256"]["v3"]
    history = bars[cursor-600:cursor]
    runs = [replay.Replay(f"{key}_{mode}", source, history, parameters=PARAMETERS[key])
            for key, source in sources.items() for mode in ("base", "fixed", "stress")]
    derived = [replay.Replay(f"{key}_rebuilt", source, history, parameters=PARAMETERS[key])
               for key, source in sources.items()]
    default = replay.Replay("default", sources["v4"], history)
    runs.append(default)
    restart = []

    def start_check(time, i):
        if time >= CHECK_START and not restart:
            for key, src in sources.items():
                restart.append(replay.Replay(key + "_july", src, bars[i-600:i], parameters=PARAMETERS[key]))
            runs.extend(restart)

    digest, coverage = replay.replay_history(rates, bars, cursor, runs, derived, start_check)
    assert digest == previous["history_sha256"] and coverage == previous["coverage"]
    baseline = next(r for r in runs if r.name == "v3_base")
    assert default.sim.signals == baseline.sim.signals and default.sim.trades == baseline.sim.trades
    runs.remove(default)
    report = dict(history_sha256=digest, coverage=coverage, source_sha256=hashes, parameters=PARAMETERS,
                  default_matches_v3=True, runs={}, restart={})
    for run in runs + derived:
        m = run.summary(folder)
        report["restart" if run in restart else "runs"][run.name] = m
        if run.name.startswith("v3_") and run not in restart:
            assert m == previous["runs"][run.name], run.name
            ledger = run.name + ".csv"
            assert (folder / ledger).read_text(encoding="utf8") == (PREVIOUS / folder.name / ledger).read_text(encoding="utf8")
        print(replay.YEAR, run.name, m["fills"], round(m["net_return"], 2),
              round(m["max_drawdown_pct"], 2), m["exits"], flush=True)
    (folder / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8")
    for key, path in SOURCES.items():
        verify.check(key, rates, bars, root=HERE, source_path=path, parameters=PARAMETERS[key])
        audit.check(key, root=HERE)


if __name__ == "__main__":
    main()
