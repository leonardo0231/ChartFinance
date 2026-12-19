from __future__ import annotations

import asyncio
from bisect import bisect_left
from contextlib import closing, contextmanager
import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
from time import perf_counter
from uuid import uuid4
import zlib

from ..mt5.adapter import PERIODS
from .program import MAX_INPUT_BYTES, MAX_OUTPUT_BYTES, finite, param_value
from .simulator import ENGINE_VERSION

WORKER = Path(__file__).with_name("worker.py").resolve()
EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
LOG = logging.getLogger(__name__)
MAX_BARS = 20_000
MAX_TICKS = 100_000
MAX_SOURCE = 64_000
MAX_JOBS = 8
MAX_AXIS_VALUES = 5
EXAMPLE_SCRIPTS = {
    "sma": ("Simple Moving Average", "indicator"),
    "ema": ("Exponential Moving Average", "indicator"),
    "rsi": ("Relative Strength Index", "indicator"),
    "macd": ("MACD", "indicator"),
    "ema-cross": ("EMA Crossover", "strategy"),
    "pa-signals": ("Price Action Signals", "indicator"),
    "xauusd-m15-strategy": ("XAUUSD M15 Price Action Confluence", "strategy"),
    "markov-trend-channel": ("Markov Trend Channel", "indicator"),
    "markov-zones": ("Markov Support & Resistance", "indicator"),
}


class ResearchError(Exception):
    def __init__(self, code, message, status=400, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()


def as_int(value, name, minimum=1, maximum=MAX_BARS):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ResearchError("INVALID_INPUT", f"{name} must be an integer from {minimum} to {maximum}")
    return value


def timestamp(value, name):
    if value is None:
        return None
    return as_int(value, name, 0, 4_102_444_800)


def as_float(value, name, minimum=0, maximum=1e12):
    if not finite(value) or not minimum <= value <= maximum:
        raise ResearchError("INVALID_INPUT", f"{name} must be finite and between {minimum} and {maximum}")
    return float(value)


def source_text(source):
    if not isinstance(source, str) or not source.strip() or len(source) > MAX_SOURCE:
        raise ResearchError("INVALID_SOURCE", f"Script source must contain 1 to {MAX_SOURCE} characters")
    return source


def title_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 100:
        raise ResearchError("INVALID_TITLE", "Script title must contain 1 to 100 characters")
    return value.strip()


def field(body, *names):
    return next((body[name] for name in names if name in body), None)


class Research:
    def __init__(self, db: Path, market):
        self.db = Path(db)
        self.market = market
        self.compute_slots = asyncio.Semaphore(2)
        self.strategy_slots = asyncio.Semaphore(1)
        self.inflight = 0
        self.tasks = {}
        self.sweeps = {}
        self.progress = {}

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.db, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn

    async def start(self):
        with self.connection() as conn:
            conn.execute(
                "UPDATE backtest_run SET status='failed', error=?, finished_at=? "
                "WHERE status IN ('queued','running')",
                (encode({"code": "INTERRUPTED", "message": "The local server restarted"}).decode(), now()),
            )
            conn.execute(
                "UPDATE parameter_sweep SET status='failed', error=?, finished_at=? WHERE status IN ('queued','running')",
                ("The local server restarted before the sweep completed", now()),
            )
            self._seed_examples(conn)

    @staticmethod
    def _seed_examples(conn):
        try:
            bundled = json.loads((EXAMPLES / "revisions.json").read_text(encoding="utf-8"))
            if not isinstance(bundled, dict):
                raise ValueError("Expected a revision mapping")
        except (OSError, ValueError):
            LOG.warning("Bundled example revisions are unavailable. Examples can be opened as drafts.")
            bundled = {}

        for script_id, (title, kind) in EXAMPLE_SCRIPTS.items():
            seed = bundled.get(script_id)
            latest = conn.execute("SELECT number,sha256,source FROM script_revision WHERE script_id=? "
                                  "ORDER BY number DESC LIMIT 1", (script_id,)).fetchone()
            if latest and (not isinstance(seed, dict)
                           or latest["sha256"] not in (seed.get("upgrade_from"), seed.get("upgrade_from_v2"),
                                                       seed.get("upgrade_from_v3"), seed.get("upgrade_from_v4"))
                           or latest["sha256"] == seed.get("source_hash")):
                continue
            try:
                source = (EXAMPLES / f"{script_id}.py").read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                LOG.warning("Example source could not be read: %s", script_id)
                continue
            stamp = now()
            conn.execute("INSERT OR IGNORE INTO script VALUES (?, ?, ?, ?, ?)",
                         (script_id, title, kind, source, stamp))
            digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
            manifest = seed.get("manifest") if isinstance(seed, dict) else None
            if not isinstance(manifest, dict) or manifest.get("kind") != kind or digest != seed.get("source_hash"):
                LOG.warning("Example revision metadata is missing or out of date: %s", script_id)
                continue
            revision_id = uuid4().hex
            conn.execute("INSERT INTO script_revision VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (revision_id, script_id, latest["number"] + 1 if latest else 1,
                          source, digest, encode(manifest).decode(), stamp))
            if latest:
                conn.execute("UPDATE script SET source=?,updated_at=? WHERE id=? AND source=?",
                             (source, stamp, script_id, latest["source"]))

    async def stop(self):
        sweeps = tuple(self.sweeps.items())
        for sweep_id, task in sweeps:
            self._finish_sweep(sweep_id, "canceled", "The local server stopped")
            task.cancel()
        if sweeps:
            await asyncio.gather(*(task for _, task in sweeps), return_exceptions=True)
        tasks = tuple(self.tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def list_scripts(self):
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT s.*, (SELECT id FROM script_revision WHERE script_id=s.id "
                "ORDER BY number DESC LIMIT 1) latest_revision FROM script s ORDER BY s.rowid"
            )
            return [dict(row) for row in rows]

    @staticmethod
    def _revision(row):
        revision = dict(row)
        revision["manifest"] = json.loads(revision["manifest"])
        return revision

    def get_script(self, script_id):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM script WHERE id=?", (script_id,)).fetchone()
            if not row:
                raise ResearchError("SCRIPT_NOT_FOUND", "Script was not found", 404)
            revisions = [self._revision(revision) for revision in conn.execute(
                "SELECT * FROM script_revision WHERE script_id=? ORDER BY number DESC", (script_id,),
            )]
        return {**dict(row), "latest_revision": revisions[0]["id"] if revisions else None,
                "revisions": revisions}

    def create_script(self, body):
        title = title_text(body.get("title"))
        kind = body.get("kind", "indicator")
        if kind not in ("indicator", "strategy"):
            raise ResearchError("INVALID_KIND", "Script kind must be indicator or strategy")
        example = "sma" if kind == "indicator" else "ema-cross"
        fallback = (EXAMPLES / f"{example}.py").read_text(encoding="utf-8")
        source = source_text(body.get("source", fallback))
        script_id = uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO script VALUES (?, ?, ?, ?, ?)",
                         (script_id, title, kind, source, now()))
        return self.get_script(script_id)

    def save_draft(self, script_id, body):
        script = self.get_script(script_id)
        source = source_text(body.get("source"))
        title = title_text(body.get("title", script["title"]))
        expected = body.get("expected_updated_at")
        with self.connection() as conn:
            row = conn.execute(
                "UPDATE script SET title=?, source=?, updated_at=? WHERE id=? "
                "AND (? IS NULL OR updated_at=?)",
                (title, source, now(), script_id, expected, expected),
            )
            if not row.rowcount:
                raise ResearchError("DRAFT_CONFLICT", "Draft changed since it was opened", 409)
        return self.get_script(script_id)

    async def validate(self, script_id, body):
        script = self.get_script(script_id)
        source = source_text(body.get("source", script["source"]))
        return await self._run({"operation": "validate", "source": source, "kind": script["kind"]})

    async def save_revision(self, script_id, body):
        script = self.get_script(script_id)
        source = source_text(body.get("source", script["source"]))
        result = await self._run({"operation": "validate", "source": source, "kind": script["kind"]})
        self._require_success(result)
        revision_id = uuid4().hex
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO script_revision "
                "SELECT ?, ?, COALESCE(MAX(number),0)+1, ?, ?, ?, ? "
                "FROM script_revision WHERE script_id=?",
                (revision_id, script_id, source, result["source_hash"],
                 encode(result["manifest"]).decode(), now(), script_id),
            )
        return self.get_revision(revision_id)

    def get_revision(self, revision_id):
        if not isinstance(revision_id, str) or not revision_id:
            raise ResearchError("INVALID_REVISION", "Choose a saved script revision")
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM script_revision WHERE id=?", (revision_id,)).fetchone()
        if row is None:
            raise ResearchError("REVISION_NOT_FOUND", "Script revision was not found", 404)
        return self._revision(row)

    @staticmethod
    def _parameters(revision, parameters):
        specs = revision["manifest"]["parameters"]
        parameters = {} if parameters is None else parameters
        if not isinstance(parameters, dict) or set(parameters) - set(specs):
            raise ResearchError("INVALID_PARAMETERS", "Parameter names must match the manifest")
        for key, value in parameters.items():
            if not param_value(specs[key], value):
                raise ResearchError("INVALID_PARAMETERS", f"Invalid value for parameter {key}")
        return {name: parameters.get(name, spec["default"]) for name, spec in specs.items()}

    @staticmethod
    def _require_success(result):
        if result["diagnostics"]:
            first = result["diagnostics"][0]
            raise ResearchError("SCRIPT_ERROR", first["message"], 422, result["diagnostics"])

    async def evaluate_revision(self, revision_id, bars, parameters=None, signal_time=None, portfolio=None):
        revision = self.get_revision(revision_id)
        parameters = self._parameters(revision, parameters)
        return await self._run({
            "operation": "evaluate", "source": revision["source"], "kind": revision["manifest"]["kind"],
            "bars": bars, "parameters": parameters, "portfolio": portfolio, "signal_time": signal_time,
            "expected_dependencies": revision["manifest"].get("dependencies"),
        }, strategy=True)

    async def warmup_revision(self, revision_id, bars, parameters=None):
        revision = self.get_revision(revision_id)
        if "on_bar" not in revision["manifest"].get("events", ("on_bar",)):
            raise ResearchError("BAR_HANDLER_REQUIRED", "Closed-bar automation requires on_bar(ctx)", 422)
        closed = [bar for bar in bars if bar.get("is_closed", True)]
        if len(closed) < revision["manifest"]["warmup_bars"]:
            raise ResearchError("INCOMPLETE_WARMUP", "History does not cover the required warmup")
        result = await self.evaluate_revision(revision_id, closed, parameters, signal_time=-1)
        self._require_success(result)
        return result

    async def preview(self, body):
        kind = body.get("kind")
        expected_dependencies = None
        manifest = {}
        revision_id = field(body, "revision_id", "revisionId")
        script_id = field(body, "script_id", "scriptId")
        if revision_id:
            revision = self.get_revision(revision_id)
            manifest = revision["manifest"]
            source, kind = revision["source"], manifest["kind"]
            expected_dependencies = manifest.get("dependencies")
        elif script_id:
            script = self.get_script(script_id)
            source, kind = body.get("source", script["source"]), script["kind"]
            if script["revisions"]:
                manifest = script["revisions"][0]["manifest"]
        else:
            source = body.get("source")
        source = source_text(source)
        start = timestamp(field(body, "start", "from"), "start")
        end = timestamp(field(body, "end", "to"), "end")
        cutoff = timestamp(body.get("cutoff"), "cutoff")
        if cutoff is not None:
            if end is not None:
                raise ResearchError("INVALID_RANGE", "Use an exclusive end or an inclusive cutoff")
            end = cutoff + 1
        if start is not None and end is not None and start >= end:
            raise ResearchError("INVALID_RANGE", "Preview start must precede its exclusive end")
        snapshot_id = body.get("snapshot_id")
        limit = as_int(body.get("limit", 600), "limit", 1, MAX_BARS if snapshot_id else 5000)
        if snapshot_id:
            snapshot = await asyncio.to_thread(self.get_snapshot, snapshot_id, True)
            if any(key in body and body[key] != snapshot[key] for key in ("symbol", "timeframe")):
                raise ResearchError("SNAPSHOT_CHANNEL_MISMATCH", "The snapshot belongs to another symbol or timeframe", 409)
            bars = snapshot["bars"]
            if end is not None:
                bars = [bar for bar in bars if bar["time"] < end]
            emit_from = start if start is not None else snapshot["from"]
            if (start is None and bars and body.get("show_warmup") is True
                    and kind == "indicator" and "market" not in manifest.get("inputs", ())):
                emit_from = bars[0]["time"]
            if len(bars) > limit:
                emit_from = max(emit_from, bars[-limit]["time"])
            symbol, timeframe, instrument = snapshot["symbol"], snapshot["timeframe"], snapshot["instrument"]
            connection_key = snapshot.get("connection_key")
        else:
            symbol, timeframe = self._channel(body)
            default_warmup = manifest.get("warmup_bars", 0) if "market" in manifest.get("inputs", ()) else 0
            warmup = as_int(body.get("warmup", default_warmup), "warmup", 0, 5000)
            data = await self.market.bars(symbol, timeframe, start=start, end=end,
                                          limit=limit + (warmup if start is None else 0),
                                          **({"live_preview": True} if body.get("live") is True else {}))
            bars, emit_from = data["bars"], start
            if warmup and bars:
                if start is None:
                    emit_from = bars[-min(limit, len(bars))]["time"]
                else:
                    prefix = await self.market.bars(symbol, timeframe, end=bars[0]["time"], limit=warmup)
                    if prefix["connection_key"] != data["connection_key"]:
                        raise ResearchError("CONNECTION_CHANGED", "Market source changed during preview", 409)
                    bars = [row for row in prefix["bars"] if row.get("is_closed", True)] + bars
            instrument = next((row for row in await self.market.symbols(symbol) if row["symbol"] == symbol), {})
            connection_key = data["connection_key"]
            if self.market.connection_key != connection_key:
                raise ResearchError("CONNECTION_CHANGED", "Market source changed during preview", 409)
        market = {**instrument, "symbol": symbol, "timeframe": timeframe, "period": PERIODS[timeframe],
                  "connection_key": connection_key}
        result = await self._run({
            "operation": "evaluate", "source": source, "kind": kind,
            "bars": bars, "parameters": body.get("parameters"),
            "emit_from": emit_from, "expected_dependencies": expected_dependencies,
            "market": market, "snapshot_id": snapshot_id, "include_records": body.get("include_records", True),
        })
        return {"plots": [], "markers": [], "signals": [], "provisional": False, **result}

    @staticmethod
    def _channel(body):
        symbol = body.get("symbol")
        timeframe = body.get("timeframe")
        if not isinstance(symbol, str) or not symbol.strip() or len(symbol) > 64:
            raise ResearchError("INVALID_SYMBOL", "Choose a market symbol")
        if not isinstance(timeframe, str) or timeframe not in PERIODS:
            raise ResearchError("INVALID_TIMEFRAME", "Choose a supported timeframe")
        return symbol, timeframe

    async def create_snapshot(self, body):
        symbol, timeframe = self._channel(body)
        start = timestamp(field(body, "start", "from"), "start")
        end = timestamp(field(body, "end", "to"), "end")
        if start is not None and end is not None and start >= end:
            raise ResearchError("INVALID_RANGE", "Snapshot start must precede its exclusive end")
        model = body.get("model", "ohlc")
        if model not in ("ohlc", "tick"):
            raise ResearchError("INVALID_MODEL", "Choose ohlc or tick")
        warmup = as_int(body.get("warmup", 120), "warmup", 0, 5000)
        limit = as_int(body.get("limit", MAX_BARS - warmup if start is not None else 1200),
                       "limit", 1, MAX_BARS - warmup)
        tick_limit = as_int(body.get("tick_limit", MAX_TICKS), "tick_limit", 1, MAX_TICKS)
        page = await self.market.bars(symbol, timeframe, start=start, end=end, limit=limit + 1)
        period = PERIODS[timeframe]
        closed = [bar for bar in page["bars"] if bar.get("is_closed", True)
                  and (end is None or bar["time"] + period <= end)]
        bars = closed[-limit:]
        if not bars:
            raise ResearchError("EMPTY_SNAPSHOT", "No closed bars are available for the requested range", 422)
        report_start = bars[0]["time"] if start is None else start
        report_end = bars[-1]["time"] + period if end is None else end
        connection_key = page["connection_key"]
        instrument = next((item for item in await self.market.symbols(symbol)
                           if item["symbol"] == symbol), None)
        if not instrument:
            raise ResearchError("SYMBOL_NOT_FOUND", "Symbol metadata was not found", 404)
        saved_instrument = {field: instrument[field] for field in (
            "symbol", "digits", "point", "tick_size", "contract_size", "currency_profit",
            "currency_base", "volume_min", "volume_max", "volume_step", "chart_mode", "stops_level",
        ) if field in instrument}

        prefix = []
        if warmup:
            before = await self.market.bars(symbol, timeframe, end=report_start, limit=warmup)
            if before["connection_key"] != connection_key:
                raise ResearchError("CONNECTION_CHANGED", "Market source changed during snapshot capture", 409)
            prefix = [bar for bar in before["bars"] if bar.get("is_closed", True)
                      and bar["time"] + period <= report_start]
        truncated = start is not None and (len(closed) > limit or page.get("next_cursor") is not None)
        coverage = {
            **(page.get("coverage") or {}), "truncated": truncated,
            "start": bars[0]["time"], "first": bars[0]["time"],
            "end": bars[-1]["time"] + period, "last": bars[-1]["time"],
        }
        if truncated:
            coverage.update(complete=False, reason="Requested history exceeds the bar limit")
        ticks = []
        tick_coverage = None
        if model == "tick":
            if not hasattr(self.market, "ticks"):
                raise ResearchError("TICKS_UNAVAILABLE", "Tick history is unavailable", 422)
            data = await self.market.ticks(symbol, report_start * 1000, report_end * 1000, limit=tick_limit)
            if data.get("connection_key") != connection_key:
                raise ResearchError("CONNECTION_CHANGED", "Market source changed during tick capture", 409)
            ticks = data["ticks"]
            tick_coverage = await asyncio.to_thread(self._verify_tick_coverage, bars, ticks, period, data["coverage"])

        bar_sources = page.get("source", connection_key)
        connection = getattr(self.market, "connection", None)
        account_currency = "USD"
        if connection:
            info = await connection()
            if info.get("connection_key") not in (None, connection_key):
                raise ResearchError("CONNECTION_CHANGED", "Market source changed during snapshot capture", 409)
            account_currency = info.get("currency") or account_currency
        manifest = {
            "symbol": symbol, "timeframe": timeframe, "from": report_start, "to": report_end,
            "bar_count": len(bars), "warmup_count": len(prefix), "tick_count": len(ticks),
            "model": model, "coverage": coverage, "tick_coverage": tick_coverage,
            "connection_key": connection_key, "instrument": saved_instrument,
            "source": bar_sources, "account_currency": account_currency,
        }
        return await asyncio.to_thread(self._store_snapshot, manifest, {"bars": prefix + bars, "ticks": ticks})

    @staticmethod
    def _verify_tick_coverage(bars, ticks, period, coverage):
        usable = [tick["time_msc"] for tick in ticks
                  if finite(tick["bid"]) and finite(tick["ask"]) and 0 < tick["bid"] <= tick["ask"]]
        missing = 0
        for bar in bars:
            index = bisect_left(usable, bar["time"] * 1000)
            if index == len(usable) or usable[index] >= (bar["time"] + period) * 1000:
                missing += 1
        return {
            **coverage,
            "complete": bool(coverage["complete"] and not missing),
            "usable_quote_count": len(usable),
            "missing_bar_count": missing,
            "reason": coverage.get("reason") or (
                f"{missing} of {len(bars)} report bars have no executable bid/ask quote" if missing else None
            ),
        }

    def _store_snapshot(self, manifest, data):
        snapshot_id = uuid4().hex
        payload = encode(data)
        sha256 = hashlib.sha256(encode(manifest) + b"\0" + payload).hexdigest()
        manifest = {**manifest, "sha256": sha256, "created_at": now(), "id": snapshot_id}
        with self.connection() as conn:
            conn.execute("INSERT INTO dataset_snapshot VALUES (?, ?, ?)",
                         (snapshot_id, encode(manifest).decode(), zlib.compress(payload, level=1)))
        return manifest

    def list_snapshots(self):
        with self.connection() as conn:
            return [json.loads(row["manifest"]) for row in conn.execute(
                "SELECT manifest FROM dataset_snapshot ORDER BY rowid DESC LIMIT 100"
            )]

    def get_snapshot(self, snapshot_id, include_data=False):
        if not isinstance(snapshot_id, str) or not snapshot_id:
            raise ResearchError("INVALID_SNAPSHOT", "Choose a dataset snapshot")
        with self.connection() as conn:
            columns = "manifest,payload" if include_data else "manifest"
            row = conn.execute(f"SELECT {columns} FROM dataset_snapshot WHERE id=?", (snapshot_id,)).fetchone()
        if row is None:
            raise ResearchError("SNAPSHOT_NOT_FOUND", "Dataset snapshot was not found", 404)
        manifest = json.loads(row["manifest"])
        if include_data:
            manifest.update(json.loads(zlib.decompress(row["payload"])))
        return manifest

    def _backtest_settings(self, body):
        snapshot = self.get_snapshot(field(body, "snapshot_id", "snapshotId"))
        revision = self.get_revision(field(body, "revision_id", "revisionId"))
        if revision["manifest"]["kind"] != "strategy":
            raise ResearchError("INVALID_KIND", "A saved strategy revision is required")
        parameters = self._parameters(revision, body.get("parameters"))
        required_warmup = revision["manifest"]["warmup_bars"]
        if snapshot["warmup_count"] < required_warmup and body.get("sample") != "out_of_sample":
            raise ResearchError(
                "INCOMPLETE_WARMUP", f"This strategy needs {required_warmup} bars before the test range",
                422,
            )
        model = body.get("model", snapshot["model"])
        if model not in ("ohlc", "tick"):
            raise ResearchError("INVALID_MODEL", "Choose ohlc or tick")
        deployment = revision["manifest"].get("deployment")
        if deployment and (snapshot["symbol"], snapshot["timeframe"]) != (deployment["symbol"], deployment["timeframe"]):
            raise ResearchError("INVALID_DATASET", f"Choose a {deployment['symbol']} {deployment['timeframe']} snapshot", 422)
        if revision["manifest"].get("tick_only") and model != "tick":
            raise ResearchError("INVALID_MODEL", "This strategy requires ordered Bid/Ask ticks", 422)
        if model == "ohlc" and "on_bar" not in revision["manifest"].get("events", ()):
            raise ResearchError("INVALID_MODEL", "This strategy only handles tick events", 422)
        strict = body.get("strict", True)
        if type(strict) is not bool:
            raise ResearchError("INVALID_INPUT", "strict must be a boolean")
        if model == "tick":
            tick_coverage = snapshot["tick_coverage"]
            if not tick_coverage or not tick_coverage.get("usable_quote_count", snapshot["tick_count"]) or (
                strict and not tick_coverage["complete"]
            ):
                raise ResearchError("INCOMPLETE_TICKS", "The snapshot lacks sufficient tick coverage", 422,
                                    tick_coverage)
        sample = body.get("sample", "full")
        if sample not in ("full", "in_sample", "out_of_sample"):
            raise ResearchError("INVALID_SAMPLE", "Choose the full range, in-sample or out-of-sample")
        split = timestamp(body.get("split"), "split") if sample != "full" else None
        if sample != "full" and (split is None or not snapshot["from"] < split < snapshot["to"]):
            raise ResearchError("INVALID_SPLIT", "Choose a split between the snapshot boundaries")
        settings = {
            "model": model, "strict": strict, "parameters": parameters,
            "sample": sample, "split": split,
            "from": split if sample == "out_of_sample" else snapshot["from"],
            "to": split if sample == "in_sample" else snapshot["to"],
            "initial_cash": as_float(body.get("initial_cash", 10000), "initial_cash", 1),
            "commission": as_float(body.get("commission", 0), "commission"),
            "slippage_points": as_float(body.get("slippage_points", 0), "slippage_points", 0, 100_000),
            "volume": as_float(body.get("volume", 0.1), "volume", 0.000001, 100_000),
            "swap_per_lot_per_day": as_float(body.get("swap_per_lot_per_day", 0),
                                            "swap_per_lot_per_day", -1e6, 1e6),
            "currency_conversion": as_float(body.get("currency_conversion", 1),
                                            "currency_conversion", 1e-9, 1e6),
        }
        for name, maximum in (("spread_points", 100_000), ("sl", 1e12), ("tp", 1e12)):
            value = body.get(name)
            settings[name] = None if value is None else as_float(
                value, name, 0 if name == "spread_points" else 1e-12, maximum,
            )
        instrument = snapshot["instrument"]
        settings["warnings"] = []
        if model == "ohlc" and instrument.get("chart_mode") not in (None, 0, "bid"):
            settings["warnings"].append("This symbol's bars may be based on Last; the model assumes Bid.")
        if not snapshot["coverage"].get("complete", True):
            settings["warnings"].append("Bar coverage is incomplete for the requested range.")
        if model == "tick" and not snapshot["tick_coverage"]["complete"]:
            detail = snapshot["tick_coverage"].get("reason") or "Results reflect recorded ticks."
            settings["warnings"].append(f"Tick coverage is incomplete. {detail}")
        if (instrument.get("currency_profit") not in (None, "", snapshot["account_currency"])
                and "currency_conversion" not in body):
            settings["warnings"].append("Profit and account currencies differ; no conversion rate was supplied.")
        return snapshot, revision, settings

    @staticmethod
    def _insert_run(conn, snapshot_id, revision_id, settings):
        run_id = uuid4().hex
        conn.execute(
            "INSERT INTO backtest_run (id,snapshot_id,revision_id,status,settings,created_at) "
            "VALUES (?,?,?,'queued',?,?)",
            (run_id, snapshot_id, revision_id, encode(settings).decode(), now()),
        )
        return run_id

    async def create_backtest(self, body):
        if len(self.tasks) >= MAX_JOBS:
            raise ResearchError("QUEUE_FULL", "Wait for a backtest to finish or cancel one", 429)
        snapshot, revision, settings = self._backtest_settings(body)
        with self.connection() as conn:
            run_id = self._insert_run(conn, snapshot["id"], revision["id"], settings)
        self._schedule_run(run_id, snapshot["id"], revision, settings)
        return self.get_backtest(run_id)

    def _schedule_run(self, run_id, snapshot_id, revision, settings):
        task = asyncio.create_task(self._backtest_job(run_id, snapshot_id, revision, settings))
        self.tasks[run_id] = task
        task.add_done_callback(lambda _: self._clear_task(run_id))
        return task

    @staticmethod
    def _sweep_axes(revision, requested):
        if not isinstance(requested, list) or len(requested) != 2:
            raise ResearchError("INVALID_AXES", "Choose two numeric strategy parameters")
        params = revision["manifest"]["parameters"]
        axes = []
        for axis in requested:
            if not isinstance(axis, dict) or not isinstance(axis.get("name"), str):
                raise ResearchError("INVALID_AXES", "Choose valid parameter names")
            name = axis["name"]
            spec = params.get(name)
            if not spec or spec["type"] not in ("number", "integer"):
                raise ResearchError("INVALID_AXES", f"{name} must be a numeric parameter")
            steps = as_int(axis.get("steps"), "axis value count", 2, MAX_AXIS_VALUES)
            low, high = axis.get("min"), axis.get("max")
            if not param_value(spec, low) or not param_value(spec, high) or low >= high:
                raise ResearchError("INVALID_AXES", f"{name} needs an increasing range within its parameter bounds")
            if spec["type"] == "integer":
                step, remainder = divmod(high - low, steps - 1)
                if remainder:
                    raise ResearchError("INVALID_AXES", f"{name} needs an equal whole-number step")
                values = [low + step * index for index in range(steps)]
            else:
                minimum, maximum = Decimal(str(low)), Decimal(str(high))
                step = (maximum - minimum) / (steps - 1)
                values = [float(minimum + step * index) for index in range(steps - 1)] + [high]
            if len(set(values)) != steps:
                raise ResearchError("INVALID_AXES", f"{name} needs {steps} distinct values")
            axes.append({"name": name, "values": values})
        if axes[0]["name"] == axes[1]["name"]:
            raise ResearchError("INVALID_AXES", "Choose two different parameters")
        return axes

    async def create_sweep(self, body):
        if any(not task.done() for task in self.sweeps.values()):
            raise ResearchError("SWEEP_BUSY", "Wait for the current sweep or cancel it", 429)
        snapshot, revision, settings = self._backtest_settings(body)
        axes = self._sweep_axes(revision, body.get("axes"))
        sweep_id = uuid4().hex
        members = []
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO parameter_sweep(id,snapshot_id,revision_id,status,axes,created_at) "
                "VALUES(?,?,?,'queued',?,?)",
                (sweep_id, snapshot["id"], revision["id"], encode(axes).decode(), now()),
            )
            for y, y_value in enumerate(axes[1]["values"]):
                for x, x_value in enumerate(axes[0]["values"]):
                    parameters = {**settings["parameters"], axes[0]["name"]: x_value, axes[1]["name"]: y_value}
                    run_settings = {**settings, "parameters": parameters}
                    run_id = self._insert_run(conn, snapshot["id"], revision["id"], run_settings)
                    conn.execute("INSERT INTO sweep_cell(sweep_id,x,y,run_id) VALUES(?,?,?,?)",
                                 (sweep_id, x, y, run_id))
                    members.append((run_id, run_settings))
        task = asyncio.create_task(self._sweep_loop(sweep_id, snapshot["id"], revision, members))
        self.sweeps[sweep_id] = task
        task.add_done_callback(lambda _: self.sweeps.pop(sweep_id, None))
        return self.get_sweep(sweep_id)

    async def _sweep_loop(self, sweep_id, snapshot_id, revision, members):
        try:
            with self.connection() as conn:
                changed = conn.execute(
                    "UPDATE parameter_sweep SET status='running' WHERE id=? AND status='queued'", (sweep_id,),
                ).rowcount
            if not changed:
                return
            for run_id, settings in members:
                while len(self.tasks) >= MAX_JOBS:
                    await asyncio.wait(tuple(self.tasks.values()), return_when=asyncio.FIRST_COMPLETED)
                task = self._schedule_run(run_id, snapshot_id, revision, settings)
                try:
                    await task
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
            with self.connection() as conn:
                successful = conn.execute(
                    "SELECT EXISTS(SELECT 1 FROM sweep_cell WHERE sweep_id=? AND return_pct IS NOT NULL)",
                    (sweep_id,),
                ).fetchone()[0]
            self._finish_sweep(sweep_id, "completed" if successful else "failed",
                               None if successful else "No parameter combination completed")
        except asyncio.CancelledError:
            self._finish_sweep(sweep_id, "canceled", "Sweep canceled")
            raise
        except Exception:
            self._finish_sweep(sweep_id, "failed", "The local sweep could not finish")

    def _finish_sweep(self, sweep_id, status, error=None):
        finished = now()
        with self.connection() as conn:
            changed = conn.execute(
                "UPDATE parameter_sweep SET status=?, error=?, finished_at=? "
                "WHERE id=? AND status IN ('queued','running')",
                (status, error, finished, sweep_id),
            ).rowcount
            if changed and status in ("failed", "canceled"):
                code = "CANCELED" if status == "canceled" else "SWEEP_FAILED"
                conn.execute(
                    "UPDATE backtest_run SET status=?, error=?, finished_at=? "
                    "WHERE status IN ('queued','running') AND id IN "
                    "(SELECT run_id FROM sweep_cell WHERE sweep_id=?)",
                    (status, encode({"code": code, "message": error}).decode(), finished, sweep_id),
                )

    async def cancel_sweep(self, sweep_id):
        self._finish_sweep(sweep_id, "canceled", "Sweep canceled")
        task = self.sweeps.get(sweep_id)
        if task is not None:
            task.cancel()
        return self.get_sweep(sweep_id)

    @staticmethod
    def _sweep_row(row):
        item = dict(row)
        item["axes"] = json.loads(item["axes"])
        return item

    def list_sweeps(self):
        with self.connection() as conn:
            return [self._sweep_row(row) for row in conn.execute(
                "SELECT * FROM parameter_sweep ORDER BY created_at DESC LIMIT 30"
            )]

    def get_sweep(self, sweep_id):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM parameter_sweep WHERE id=?", (sweep_id,)).fetchone()
            if row is None:
                raise ResearchError("SWEEP_NOT_FOUND", "Parameter sweep was not found", 404)
            cells = [dict(cell) for cell in conn.execute(
                "SELECT c.x,c.y,c.run_id,c.return_pct,r.status,r.error,r.duration_ms "
                "FROM sweep_cell c JOIN backtest_run r ON c.run_id=r.id WHERE c.sweep_id=? ORDER BY c.y,c.x",
                (sweep_id,),
            )]
        for cell in cells:
            cell["error"] = json.loads(cell["error"]) if cell["error"] else None
        return {**self._sweep_row(row), "cells": cells}

    def _clear_task(self, run_id):
        self.tasks.pop(run_id, None)
        self.progress.pop(run_id, None)

    async def _backtest_job(self, run_id, snapshot_id, revision, settings):
        started = perf_counter()
        try:
            async with self.compute_slots:
                with self.connection() as conn:
                    changed = conn.execute("UPDATE backtest_run SET status='running' WHERE id=? AND status='queued'",
                                           (run_id,)).rowcount
                if not changed:
                    return
                self.progress[run_id] = 0.02
                started = perf_counter()
                snapshot = await asyncio.to_thread(self.get_snapshot, snapshot_id, True)
                bars = snapshot.pop("bars")
                effective_start = settings["from"]
                period = PERIODS[snapshot["timeframe"]]
                available = sum(bar["time"] + period <= effective_start for bar in bars)
                if available < revision["manifest"]["warmup_bars"]:
                    raise ResearchError("INCOMPLETE_WARMUP", "Too few preceding closed bars to start this run", 422)
                ticks = snapshot.pop("ticks") if settings["model"] == "tick" else []
                snapshot.pop("ticks", None)
                result = await self._worker({
                    "operation": "backtest", "source": revision["source"], "kind": "strategy",
                    "parameters": settings["parameters"], "bars": bars, "ticks": ticks,
                    "expected_dependencies": revision["manifest"].get("dependencies"),
                    "snapshot": {**snapshot, "from": settings["from"], "to": settings["to"]},
                    "settings": settings,
                }, timeout=20, run_id=run_id)
                self._require_success(result)
                result["metadata"] = {
                    "snapshot": snapshot, "revision_id": revision["id"], "revision_hash": revision["sha256"],
                    "model": settings["model"], "engine_version": ENGINE_VERSION,
                    "python_version": platform.python_version(),
                    "fill_model": ("market on next eligible quote; limits rest until a valid Bid/Ask touch, replacement or cancellation"
                                   if settings["model"] == "tick"
                                   else "next bar open, Bid-based OHLC, stop first on ambiguous ranges"),
                    "time_precision": ("tick milliseconds" if settings["model"] == "tick"
                                       else "bar opening time, including modeled intrabar exits"),
                    "equity_sampling": ("every tradable quote, chart sampled at bar close"
                                        if settings["model"] == "tick" else "bar close"),
                    "cost_basis": "fees and swap; spread and slippage are incorporated in execution prices",
                    "settings": settings,
                }
                payload, size = await asyncio.to_thread(self._encode_result, result)
                with self.connection() as conn:
                    conn.execute(
                        "UPDATE backtest_run SET status='completed', progress=1, result=?, "
                        "duration_ms=?, output_bytes=?, finished_at=? WHERE id=? AND status='running'",
                        (payload, int((perf_counter() - started) * 1000), size, now(), run_id),
                    )
                    conn.execute("UPDATE sweep_cell SET return_pct=? WHERE run_id=?",
                                 (result["metrics"]["return_pct"], run_id))
        except asyncio.CancelledError:
            self._finish_error(run_id, "canceled", "CANCELED", "Backtest canceled")
            raise
        except ResearchError as exc:
            self._finish_error(run_id, "failed", exc.code, exc.message, exc.details)
        except (Exception, SystemExit) as exc:
            self._finish_error(run_id, "failed", "BACKTEST_FAILED", str(exc)[:400])

    @staticmethod
    def _encode_result(result):
        raw = encode(result)
        return zlib.compress(raw, 1), len(raw)

    def _finish_error(self, run_id, status, code, message, details=None):
        with self.connection() as conn:
            conn.execute(
                "UPDATE backtest_run SET status=?, error=?, finished_at=? WHERE id=? "
                "AND status IN ('queued','running')",
                (status, encode({"code": code, "message": message, "details": details}).decode(),
                 now(), run_id),
            )

    async def cancel_backtest(self, run_id):
        self._finish_error(run_id, "canceled", "CANCELED", "Backtest canceled")
        task = self.tasks.get(run_id)
        if task is not None:
            task.cancel()
        return await asyncio.to_thread(self.get_backtest, run_id)

    def _run_row(self, row):
        run = dict(row)
        run["settings"] = json.loads(run["settings"])
        run["error"] = json.loads(run["error"]) if run["error"] else None
        if run["status"] == "running":
            run["progress"] = self.progress.get(run["id"], run["progress"])
        return run

    def list_backtests(self):
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT id,snapshot_id,revision_id,status,progress,settings,error,created_at,"
                "finished_at,duration_ms,output_bytes FROM backtest_run ORDER BY created_at DESC LIMIT 100"
            )
            return [self._run_row(row) for row in rows]

    def get_backtest(self, run_id):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM backtest_run WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ResearchError("BACKTEST_NOT_FOUND", "Backtest was not found", 404)
        run = self._run_row(row)
        run["result"] = json.loads(zlib.decompress(run["result"])) if run["result"] else None
        return run

    def _completed(self, run_id):
        run = self.get_backtest(run_id)
        if run["status"] != "completed":
            raise ResearchError("BACKTEST_UNAVAILABLE", "Backtest must complete first", 409)
        return run

    def trades(self, run_id, offset=0, limit=100):
        offset = as_int(offset, "offset", 0, 30_000)
        limit = as_int(limit, "limit", 1, 500)
        trades = self._completed(run_id)["result"]["trades"]
        return {"trades": trades[offset:offset + limit], "total": len(trades), "offset": offset, "limit": limit}

    def export(self, run_id, format):
        run = self._completed(run_id)
        if format == "json":
            return encode(run).decode()
        if format != "csv":
            raise ResearchError("INVALID_FORMAT", "Choose CSV or JSON")
        output = io.StringIO(newline="")
        keys = ("id", "side", "volume", "signal_time", "submitted_time", "submitted_time_msc",
                "entry_time", "entry_time_msc",
                "entry_sequence", "entry_price", "exit_time", "exit_time_msc", "exit_sequence",
                "exit_price", "gross_pnl", "commission", "swap", "pnl", "exit_reason")
        writer = csv.DictWriter(output, fieldnames=keys)
        writer.writeheader()
        writer.writerows(run["result"]["trades"])
        return output.getvalue()

    async def _run(self, request, strategy=False):
        if self.inflight >= MAX_JOBS and not strategy:
            raise ResearchError("QUEUE_FULL", "The calculation queue is full", 429)
        self.inflight += 1
        try:
            slots = self.strategy_slots if strategy else self.compute_slots
            async with slots:
                return await self._worker(request, timeout=4)
        finally:
            self.inflight -= 1

    async def _worker(self, request, timeout, run_id=None):
        payload = await asyncio.to_thread(encode, request)
        if len(payload) > MAX_INPUT_BYTES:
            raise ResearchError("INPUT_LIMIT", "Calculation input exceeds its size limit", 413)
        keep = {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP"}
        env = {key: value for key, value in os.environ.items() if key.upper() in keep}
        env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(WORKER), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            creationflags=creationflags,
        )

        async def feed():
            try:
                process.stdin.write(payload)
                await process.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                process.stdin.close()

        async def output():
            data = bytearray()
            while block := await process.stdout.read(65_536):
                data.extend(block)
                if len(data) > MAX_OUTPUT_BYTES:
                    raise ResearchError("OUTPUT_LIMIT", "Calculation output exceeds its size limit", 422)
            return data

        async def progress():
            try:
                while line := await process.stderr.readline():
                    value = line.strip()
                    if run_id and value.isdigit():
                        self.progress[run_id] = min(0.98, max(0.02, int(value[:3]) / 100))
            except ValueError:
                while await process.stderr.read(65_536):
                    pass

        tasks = [asyncio.create_task(coroutine) for coroutine in (feed(), output(), progress())]
        try:
            async with asyncio.timeout(timeout):
                _, response, _ = await asyncio.gather(*tasks)
                await process.wait()
            if process.returncode:
                raise ResearchError("WORKER_EXITED", "Calculation worker exited early", 422)
            try:
                return await asyncio.to_thread(json.loads, response)
            except ValueError as exc:
                raise ResearchError("WORKER_RESPONSE", "Calculation worker returned an invalid response", 500) from exc
        except TimeoutError as exc:
            raise ResearchError("SCRIPT_TIMEOUT", f"Calculation exceeded {timeout} seconds", 422) from exc
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # Drain any bytes buffered before termination so Windows can close the pipes.
            await asyncio.gather(process.stdout.read(), process.stderr.read(), process.wait(),
                                 return_exceptions=True)
