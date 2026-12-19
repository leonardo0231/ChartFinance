"""Diagnose divergence on submitted plans. Only the diagnostic arm transplants prior Smart Zones."""
import json
import numpy as np
from datetime import UTC, datetime

from run import HERE, NEW, SPLIT, replay, sha
from chartfinance.research.program import Program


def main():
    rates, bars, cursor = replay.load_history()
    folder = HERE / str(replay.YEAR)
    checks = json.loads((folder / "checks.json").read_text())
    source = NEW.read_text(encoding="utf8")
    results = []
    for part in ("dev", "eval"):
        start = cursor if part == "dev" else int(np.searchsorted(rates["time"], SPLIT))
        for row in checks.get(part + "_fixed_stress", {}).get("rolling_602_differences", []):
            stamp = datetime.fromisoformat(row["bar"]).replace(tzinfo=UTC).timestamp()
            last = int(np.searchsorted(rates["time"], stamp))
            programs = {k:Program(source, "strategy", {}) for k in ("continuous", "rolling", "rolling_with_zones")}
            events = {k:[] for k in programs}
            for i in range(start-600, last+1):
                if i == last-10:
                    # Before any of the last 11 bars are processed. All other rolling state stays intact.
                    programs["rolling_with_zones"].state["smart_zones"] = list(programs["continuous"].state["smart_zones"])
                for name, p in programs.items():
                    if name != "continuous" and i < last-601:
                        continue
                    signals = p.bar(bars[i], {})
                    if i >= last-10:
                        events[name].extend(dict(bar=replay.iso(s["time"]), side=s["side"], limit=s.get("limit"))
                                            for s in signals)
            assert events["continuous"][-1]["bar"] == row["bar"]
            assert events["continuous"][-1]["limit"] == float(row["expected_limit"])
            assert events["continuous"][-1] == events["rolling_with_zones"][-1]
            assert events["continuous"][-1:] != events["rolling"][-1:]
            results.append(dict(bar=row["bar"], paths=events))
    output = dict(source_sha256=sha(source), no_portfolio=True, cases=results)
    (folder / "rolling.json").write_text(json.dumps(output, indent=2)+"\n", encoding="utf8")
    print(replay.YEAR, len(results), "differences reproduced and isolated")


if __name__ == "__main__":
    main()
