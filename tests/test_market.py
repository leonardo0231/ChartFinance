import asyncio
from datetime import timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from time import sleep
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from chartfinance.market import Market, MarketError
from chartfinance.mt5.cache import MarketCache
from chartfinance.mt5.fixture import FixtureSource


MIGRATION = Path(__file__).resolve().parents[1] / "backend" / "migrations" / "002_market.sql"


class Clock:
    def __init__(self):
        self.stamp = 1_800_000_000 + 58

    def __call__(self):
        return self.stamp


class FakeTerminal:
    TIMEFRAME_M1 = "M1"
    COPY_TICKS_ALL = -1

    def __init__(self, clock):
        self.clock = clock
        self.source = FixtureSource(clock)
        self.connected = True
        self.account_server = "Test-Demo"
        self.corrections = {}
        self.range_calls = []

    def terminal_info(self):
        return SimpleNamespace(connected=self.connected, trade_allowed=True, tradeapi_disabled=False,
                               build=6000, maxbars=100_000)

    def account_info(self):
        if self.connected:
            return SimpleNamespace(trade_mode=0, login=56789123, server=self.account_server,
                                   currency="USD", trade_allowed=True, trade_expert=True, margin_mode=0)

    def shutdown(self):
        pass

    def initialize(self, *args, **kwargs):
        return self.connected

    def last_error(self):
        return -10005, "Timeout"

    def symbol_info(self, symbol):
        return SimpleNamespace(select=True) if symbol == "EURUSD" else None

    def symbols_get(self):
        return [SimpleNamespace(
            name="EURUSD", description="Euro / US Dollar", path="Forex\\EURUSD", digits=5, point=0.00001,
            trade_tick_size=0.00001, trade_contract_size=100000, volume_min=.01, volume_max=25, volume_step=.01,
            currency_base="EUR", currency_profit="USD", currency_margin="EUR", trade_exemode=2, filling_mode=3,
            trade_mode=4, trade_stops_level=10, trade_freeze_level=0, visible=True,
        )]

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(**self.source.quote(symbol))

    def _convert(self, rows):
        for row in rows:
            row.update(self.corrections.get(row["time"], {}))
            row["spread"] = row["spread_points"]
        return rows

    def copy_rates_from_pos(self, symbol, frame, start, count):
        assert start == 0
        rows = self._convert(self.source.bars(symbol, frame, None, None, count))
        return [*rows, rows[-2].copy()] if len(rows) > 1 else rows

    def copy_rates_range(self, symbol, frame, start, end):
        assert start.tzinfo is timezone.utc and end.tzinfo is timezone.utc
        self.range_calls.append((int(start.timestamp()), int(end.timestamp())))
        return self._convert(self.source.bars(symbol, frame, int(start.timestamp()), int(end.timestamp()) + 1, 30_000))

    def copy_ticks_range(self, symbol, start, end, flags):
        assert start.tzinfo is timezone.utc and end.tzinfo is timezone.utc
        return self.source.ticks(symbol, int(start.timestamp() * 1000), int(end.timestamp() * 1000) + 1, 30000)[0]


async def next_type(queue, kind):
    async with asyncio.timeout(5):
        while True:
            event = await queue.get()
            if event["type"] == kind:
                return event


async def eventually(predicate):
    async with asyncio.timeout(5):
        while not await predicate():
            await asyncio.sleep(.02)


class MarketTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "market.db"
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(MIGRATION.read_text(encoding="utf-8"))
        db.close()
        self.clock = Clock()

    async def market(self, source="fixture", terminal=None):
        market = Market(self.path, source, clock=self.clock, poll_interval=.1, mt5_module=terminal)
        await market.start()
        self.addAsyncCleanup(market.stop)
        if terminal and terminal.connected:
            async def connected():
                return (await market.connection())["connected"]
            await eventually(connected)
        return market

    async def test_fixture_cursor_range_metadata_and_quote(self):
        market = await self.market()
        symbols = await market.symbols("British")
        self.assertEqual([row["symbol"] for row in symbols], ["GBPUSD"])
        latest = await market.bars("EURUSD", "M1", limit=20)
        earlier = await market.bars("EURUSD", "M1", cursor=latest["next_cursor"], limit=20)
        self.assertEqual(len(latest["bars"]), 20)
        self.assertEqual(len(earlier["bars"]), 20)
        self.assertEqual(earlier["bars"][-1]["time"] + 60, latest["bars"][0]["time"])
        self.assertFalse(latest["bars"][-1]["is_closed"])
        self.assertTrue(all(row["is_closed"] for row in earlier["bars"]))
        from_time = earlier["bars"][0]["time"]
        to_time = latest["bars"][0]["time"]
        exact = await market.bars("EURUSD", "M1", from_time, to_time)
        self.assertEqual(exact["bars"], earlier["bars"])
        self.assertIsNone(exact["next_cursor"])
        self.assertTrue(exact["coverage"]["complete"])
        quote = await market.quote("EURUSD")
        self.assertGreater(quote["ask"], quote["bid"])
        self.assertEqual(latest["bars"][-1]["close"], quote["bid"])
        for timeframe in ("M5", "M15", "M30", "H1", "H4", "D1"):
            self.assertEqual((await market.bars("EURUSD", timeframe, limit=2))["bars"][-1]["close"], quote["bid"])
        with self.assertRaises(MarketError):
            await market.mt5_call(lambda _: None)

    async def test_shared_stream_emits_one_close_then_skips_catchup(self):
        market = await self.market()
        queue, release = await market.subscribe("EURUSD", "M1")
        second_queue, second_release = await market.subscribe("EURUSD", "M1")
        first = await next_type(queue, "snapshot")
        second = await next_type(second_queue, "snapshot")
        self.assertEqual(first["stream_id"], second["stream_id"])
        self.assertEqual((await market.status())["channels"], 1)
        closed = []

        async def listener(_, __, bar, ___):
            closed.append(bar["time"])

        market.add_closed_listener(listener)
        self.clock.stamp += 3
        changed = await next_type(queue, "bar.closed")
        other = await next_type(second_queue, "bar.closed")
        self.assertEqual(changed, other)
        timestamp = first["payload"]["bars"][-1]["time"]
        self.assertEqual(changed["payload"]["bar"]["time"], timestamp)
        self.assertGreater(changed["payload"]["bar"]["revision"], first["payload"]["bars"][-1]["revision"])
        self.clock.stamp += 4 * 60
        caught_up = await next_type(queue, "snapshot")
        self.assertNotEqual(caught_up["stream_id"], first["stream_id"])
        self.assertEqual(caught_up["seq"], caught_up["payload"]["watermark"])
        self.assertEqual(closed, [timestamp])
        release()
        self.assertEqual((await market.status())["channels"], 1)
        second_release()
        self.assertEqual((await market.status())["channels"], 0)

    async def test_native_reconnect_corrected_bars_and_disk_cache(self):
        fake = FakeTerminal(self.clock)
        market = await self.market("mt5", fake)
        lease, release = await market.subscribe("EURUSD", "M1")
        initial = await next_type(lease, "snapshot")
        times = [bar["time"] for bar in initial["payload"]["bars"]]
        self.assertEqual(times, sorted(set(times)))
        self.assertEqual((await market.status())["account"], "••••9123")
        self.assertNotIn("login", await market.status())
        past = initial["payload"]["bars"][-2]
        fake.corrections[past["time"]] = {"close": past["open"]}
        correction = await next_type(lease, "bar.corrected")
        self.assertEqual(correction["payload"]["bar"]["revision"], past["revision"] + 1)
        fake.connected = False
        disconnect = await next_type(lease, "connection")
        self.assertFalse(disconnect["payload"]["connected"])
        cached = await market.bars("EURUSD", "M1", limit=20)
        self.assertEqual(len(cached["bars"]), 20)
        self.assertIn("cached", cached["coverage"]["reason"])
        self.clock.stamp += 6 * 60
        fake.connected = True
        repaired = await next_type(lease, "snapshot")
        self.assertNotEqual(repaired["stream_id"], initial["stream_id"])
        latest = repaired["payload"]["bars"][-1]["time"]
        self.assertEqual(latest, self.clock.stamp // 60 * 60)
        self.assertTrue(fake.range_calls)
        self.assertTrue(any(bar["time"] == latest - 4 * 60 for bar in repaired["payload"]["bars"]))
        release()
        offline = FakeTerminal(self.clock)
        offline.connected = False
        other = await self.market("mt5", offline)
        self.assertFalse((await other.status())["connected"])
        self.assertEqual((await other.bars("EURUSD", "M1", limit=20))["bars"][-1]["time"], latest)

    async def test_ticks_same_millisecond_order_and_uncertain_overlap(self):
        market = await self.market()
        lower = (self.clock.stamp // 60 - 2) * 60_000
        upper = lower + 60_000
        result = await market.ticks("EURUSD", lower, upper)
        self.assertTrue(result["coverage"]["complete"])
        ordered = [(row["time_msc"], row["sequence"]) for row in result["ticks"]]
        self.assertEqual(ordered, sorted(ordered))
        self.assertEqual(ordered[2][0], ordered[3][0])
        self.assertEqual((await market.ticks("EURUSD", lower, upper, limit=2))["coverage"]["complete"], False)
        native = MarketCache(self.path)
        native.save_ticks("test", "EURUSD", lower, upper, result["ticks"], True, None)
        native.save_ticks("test", "EURUSD", lower, upper, result["ticks"], True, None)
        stored, complete, _ = native.ticks("test", "EURUSD", lower, upper, 100)
        self.assertTrue(complete)
        self.assertEqual(len(stored), len(ordered))
        native.save_ticks("test", "EURUSD", lower, upper, result["ticks"][:3] + result["ticks"][4:], True, None)
        stored, complete, reason = native.ticks("test", "EURUSD", lower, upper, 100)
        self.assertFalse(complete)
        self.assertIn("multiplicity", reason)
        self.assertEqual(len(stored), len(ordered))

    async def test_native_ticks_are_half_open_and_replay_from_cache(self):
        terminal = FakeTerminal(self.clock)
        market = await self.market("mt5", terminal)
        lower = (self.clock.stamp // 60 - 32) * 60_000 + 17_000
        upper = lower + 15 * 60_000 + 2 * 60_000 + 18_000
        result = await market.ticks("EURUSD", lower, upper)
        self.assertTrue(result["coverage"]["complete"])
        ticks = result["ticks"]
        self.assertTrue(all(lower <= tick["time_msc"] < upper for tick in ticks))
        positions = [(tick["time_msc"], tick["sequence"]) for tick in ticks]
        self.assertEqual(positions, sorted(set(positions)))
        self.assertTrue(any(tick["sequence"] == 1 for tick in ticks))
        terminal.connected = False
        offline = FakeTerminal(self.clock)
        offline.connected = False
        reopened = await self.market("mt5", offline)
        self.assertEqual(await reopened.ticks("EURUSD", lower, upper), result)

    async def test_native_timeout_invalidation_and_queued_work_cancellation(self):
        market = await self.market("mt5", FakeTerminal(self.clock))
        called = []

        def slow(_):
            called.append("started")
            sleep(.3)

        initial = asyncio.create_task(market.mt5_call(slow, timeout=.1))
        await asyncio.sleep(.03)
        with self.assertRaisesRegex(MarketError, "deadline"):
            await market.mt5_call(lambda _: called.append("late"), timeout=.02)
        with self.assertRaisesRegex(MarketError, "timed out"):
            await initial
        self.assertFalse((await market.connection())["connected"])
        await asyncio.sleep(.32)
        self.assertEqual(called, ["started"])
