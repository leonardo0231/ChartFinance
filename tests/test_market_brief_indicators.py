import asyncio
import hashlib
from types import SimpleNamespace

import pytest

from chartfinance.market import Market
from chartfinance.market_brief_indicators import add_markov_evidence, _trend_evidence, _zone_evidence
from chartfinance.research.service import EXAMPLES, Research
from chartfinance.storage import migrate


def test_markov_evidence_uses_bundled_revisions_and_closed_cutoff(tmp_path):
    async def scenario():
        db = tmp_path / "brief.sqlite3"
        migrate(db)
        market = Market(db, clock=lambda: 1_700_000_040)
        research = Research(db, market)
        await market.start()
        try:
            await research.start()
            symbol, timeframe = "EURUSD", "M5"
            page = await market.bars(symbol, timeframe, limit=10)
            anchor = next(bar for bar in reversed(page["bars"]) if bar["is_closed"])
            key = page["connection_key"]
            snapshot = {"instrument": symbol, "timeframe": timeframe, "report_language": "English",
                        "latest_closed_bar_time": anchor["time"], "latest_close": anchor["close"], "evidence": []}
            ids = [research.get_script(name)["latest_revision"] for name in ("markov-zones", "markov-trend-channel")]
            assert all(ids)
            await add_markov_evidence(research, snapshot, [{"revision_id": id_} for id_ in ids + ids], key)
            zone, trend = snapshot["evidence"]
            assert zone["id"] == "markov_zone" and zone["horizon_bars"] == 6
            assert zone["status"] in ("estimated", "unavailable") and zone["samples"] >= 0
            assert trend["id"] == "markov_trend" and trend["window_slots"] == 120
            if trend["status"] == "estimated":
                assert trend["p_bullish"] + trend["p_bearish"] == pytest.approx(1)
            assert trend["as_of_utc"] <= zone["as_of_utc"]
            for item in snapshot["evidence"]:
                assert set(item).isdisjoint({"connection_key", "market", "portfolio", "records", "source"})
        finally:
            await research.stop()
            await market.stop()

    asyncio.run(scenario())


def test_unverified_revision_is_never_previewed():
    source = (EXAMPLES / "markov-zones.py").read_text(encoding="utf-8")
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    revision = {"script_id": "markov-zones", "source": source + "\n# edited", "sha256": digest,
                "manifest": {"kind": "indicator"}}
    research = SimpleNamespace(get_revision=lambda _id: revision)
    snapshot = {"instrument": "EURUSD", "timeframe": "M5", "report_language": "English",
                "latest_closed_bar_time": 1_700_000_000, "latest_close": 1.1, "evidence": []}
    asyncio.run(add_markov_evidence(research, snapshot, [{"revision_id": "edited"}], "fixture"))
    assert snapshot["evidence"] == []


def test_trend_preserves_zero_and_rejects_expired_or_other_source_estimates():
    anchor = 1_700_000_100
    fields = {"m15_close_time": anchor, "direction": -1, "window_slots": 120,
              "bear_bull": 0, "bear_bear": 25, "p_bullish": 0, "p_bearish": 1, "baseline_bullish": 0}
    record = {"event": "markov", "time": anchor - 300, "fields": fields}
    result = {"research": {"market": {"connection_key": "fixture", "symbol": "EURUSD", "timeframe": "M5"},
                           "last_closed_bar": anchor, "parameters": {"markov_window": 120}, "records": [record]}}
    estimate = _trend_evidence(result, "EURUSD", anchor, "fixture", True)
    assert estimate["status"] == "estimated" and estimate["p_bullish"] == estimate["baseline_bullish"] == 0
    assert estimate["transition_samples"] == 25 and "0.0%" in estimate["text"]
    assert _trend_evidence(result, "EURUSD", anchor, "other", False)["status"] == "unavailable"

    fields["m15_close_time"] -= 600
    record["time"] -= 600
    stale = _trend_evidence(result, "EURUSD", anchor, "fixture", False)
    assert stale["reason"] == "stale_m15_group" and stale["p_bullish"] is None


def test_zone_selects_nearest_active_band_and_keeps_missing_distinct_from_zero():
    anchor = 1_700_000_100
    visual = {"kind": "zone", "time": anchor, "bottom": 1.1, "top": 1.2,
              "stats": {"side": "support", "active": True, "scope": "side", "samples": 12,
                        "touches": 0, "horizon": 6, "bounce": 0, "break": 0.5, "unresolved": 0.5}}
    result = {"visuals": [{**visual, "bottom": 2.0, "top": 2.1}, {**visual, "time": anchor - 300}, visual]}
    zone = _zone_evidence(result, "M5", anchor, 1.25, False)
    assert (zone["lower"], zone["samples"], zone["sample_scope"]) == (1.1, 12, "side")
    assert zone["status"] == "estimated" and zone["bounce"] == zone["touches"] == 0
    assert "fresh touch" in zone["text"] and "0.0% bounce" in zone["text"]

    visual["stats"].update({"bounce": None, "break": None, "unresolved": None})
    zone = _zone_evidence(result, "M5", anchor, 1.25, True)
    assert zone["status"] == "unavailable" and zone["bounce"] is None and zone["touches"] == 0
