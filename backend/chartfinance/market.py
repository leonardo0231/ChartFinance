import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
import logging
from time import monotonic, perf_counter, time
from uuid import uuid4

from .mt5.adapter import (
    PERIODS, MarketError, NativeWorker, RealAdapter, bars_before, guarded_read, latest_bars, range_bars,
    range_ticks, read_quote, read_symbols,
)
from .mt5.cache import BAR_VALUES, MarketCache
from .mt5.fixture import FixtureSource, HISTORY_LIMIT
from .pine_market import fixture_rows, interval_end, timeframe_spec


LOG = logging.getLogger(__name__)
DEFAULT_PAGE = 600
HISTORY_CHUNK = 1500
TICK_CHUNK_MSC = 15 * 60_000
MAX_TICK_CHUNKS = 192


@dataclass
class Channel:
    symbol: str
    timeframe: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    queues: set = field(default_factory=set)
    watchers: int = 0
    task: asyncio.Task | None = None
    recent: dict = field(default_factory=dict)
    stream_id: str = field(default_factory=lambda: uuid4().hex)
    seq: int = 0
    generation: int = -1
    key: str | None = None
    last_poll_ms: float | None = None
    reported_disconnected: bool = False
    timestamp_gaps: int = 0
    last_fetched: float = -100.0
    fixture_time: int | None = None


class Market:
    def __init__(self, db, source="fixture", terminal=None, *, clock=time, poll_interval=1.0, mt5_module=None,
                 mt5_utc_offset=0):
        if source not in {"fixture", "mt5"}:
            raise ValueError("Market source must be fixture or mt5")
        self.source = source
        self.mt5_utc_offset = mt5_utc_offset if source == "mt5" else 0
        self.clock = lambda: clock() + self.mt5_utc_offset
        self.poll_interval = poll_interval
        self.cache = MarketCache(db)
        self.fixture = FixtureSource(clock)
        self.worker = NativeWorker(mt5_module) if source == "mt5" else None
        self.real = RealAdapter(terminal)
        self.channels = {}
        self.listeners = set()
        self.listener_tasks = set()
        self.heartbeat_task = None
        self.last_quote = None
        self.last_bar = None
        self.last_problem = None
        self.generation = 0
        self.connection_key = None
        self.instruments = []
        self.instrument_key = None
        self.instrument_expiry = 0
        self.instruments_lock = asyncio.Lock()
        self.history_reads = {}
        self._identity = {"connected": False, "account_type": None, "currency": None}
        if not self.worker:
            self._set_identity({
                "connected": True, "login": None, "server": "Fixture", "currency": "USD",
                "trade_mode": None, "account_type": "Fixture", "connection_key": "fixture",
                "trade_allowed": False, "trade_expert": False, "tradeapi_disabled": True,
            })

    async def start(self):
        if self.worker:
            self.connection_key = await asyncio.to_thread(self.cache.remembered_source)
            if self.connection_key and self.connection_key.startswith("mt5:"):
                _, environment, server = self.connection_key.split(":", 2)
                self._identity.update(account_type=environment.capitalize(), server=server)
            self.worker.start()
            self.heartbeat_task = asyncio.create_task(self._heartbeat())

    async def stop(self):
        tasks = list(self.listener_tasks)
        tasks.extend(channel.task for channel in self.channels.values() if channel.task)
        if self.heartbeat_task:
            tasks.append(self.heartbeat_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self.worker:
            await self.worker.stop()

    def _set_identity(self, details):
        old = self._identity
        if not details["connected"]:
            details = {**old, **details, "connected": False, "trade_allowed": False}
        names = ("connected", "login", "server", "trade_mode", "trade_allowed", "trade_expert", "tradeapi_disabled")
        changed = any(old.get(name) != details.get(name) for name in names)
        if changed:
            self.generation += 1
        new_key = details.get("connection_key")
        if old.get("connected") != details["connected"] or (new_key and new_key != self.connection_key):
            LOG.info("feed_connection source=%s state=%s generation=%d", self.source,
                     "connected" if details["connected"] else "disconnected", self.generation)
        if new_key and self.connection_key != new_key:
            self.connection_key = new_key
            self.last_quote = self.last_bar = None
        self._identity = details

    async def _heartbeat(self):
        while True:
            try:
                old_key = self.connection_key
                old_generation = self.generation
                details = await self.mt5_call(self.real.health, priority=1, timeout=4)
                self._set_identity(details)
                if self.connection_key != old_key:
                    await asyncio.to_thread(self.cache.remember_source, self.connection_key)
                if self.generation != old_generation or details["connected"] and not self.instruments:
                    # Remember metadata even if the first real session ends before a UI query.
                    await self.symbols()
                self.last_problem = None if details["connected"] else "Terminal disconnected. Check the MT5 connection in this Windows session."
            except MarketError as error:
                self.last_problem = error.message
            except Exception:
                LOG.exception("MT5 health check failed")
                self.last_problem = "Terminal status could not be refreshed."
            await asyncio.sleep(1.5)

    async def mt5_call(self, operation, *, priority=0, timeout=10):
        if not self.worker:
            raise MarketError("mt5_unavailable", "Native calls are unavailable in fixture mode.")
        native = self.worker.submit(operation, priority)
        future = asyncio.wrap_future(native)
        try:
            return await asyncio.wait_for(asyncio.shield(future), timeout)
        except TimeoutError as error:
            if not native.cancel():
                self._set_identity({"connected": False})
                self.last_problem = "A terminal request timed out. Wait for MT5 to respond and reconcile any in-flight order."
            raise MarketError("mt5_timeout", self.last_problem or "The terminal did not respond before the deadline.") from error
        except asyncio.CancelledError:
            native.cancel()
            raise
        finally:
            # A native operation may still finish after a cancelled HTTP waiter.
            if not future.done():
                future.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)

    async def connection(self):
        return {**self._identity, "source": self.source, "connection_key": self.connection_key, "generation": self.generation}

    async def status(self):
        details = await self.connection()
        login = str(details["login"]) if details.get("login") is not None else None
        masked = "••••" + login[-4:] if login and len(login) > 4 else "••••" if login else None
        channels = [item for item in self.channels.values() if item.task]
        durations = [item.last_poll_ms for item in channels if item.last_poll_ms is not None]
        return {
            "source": self.source,
            "connected": details["connected"],
            "connection_key": self.connection_key,
            "generation": self.generation,
            "account": masked,
            "account_type": details.get("account_type"),
            "server": details.get("server"),
            "currency": details.get("currency"),
            "build": details.get("build"),
            "max_bars": details.get("max_bars"),
            "trade_allowed": details.get("trade_allowed", False),
            "last_quote": self.last_quote // 1000 if self.last_quote else None,
            "last_quote_msc": self.last_quote,
            "last_bar": self.last_bar,
            "poll_ms": max(durations, default=None),
            "poll_interval": self.poll_interval,
            "channels": len(channels),
            "timestamp_gaps": sum(item.timestamp_gaps for item in channels),
            "queue_depth": self.worker.queue.qsize() if self.worker else 0,
            "message": self.last_problem,
            "binding_error": details.get("binding_error"),
        }

    async def symbols(self, query=""):
        if not self.worker:
            rows = self.fixture.symbols()
        else:
            async with self.instruments_lock:
                key = self.connection_key
                if not key:
                    return []
                if self.instrument_key != key:
                    self.instruments = await asyncio.to_thread(self.cache.symbols, key)
                    self.instrument_key = key
                    self.instrument_expiry = 0
                if self._identity["connected"] and monotonic() >= self.instrument_expiry:
                    generation = self.generation
                    try:
                        current = await self._read_market(read_symbols, priority=12)
                    except MarketError:
                        self.instrument_expiry = monotonic() + 3
                    else:
                        if generation == self.generation and key == self.connection_key and current:
                            rows = sorted(current, key=lambda row: (not row["visible"], row["symbol"]))
                            await asyncio.to_thread(self.cache.save_symbols, key, rows)
                            self.instruments = rows
                            self.instrument_expiry = monotonic() + 60
                rows = self.instruments if key == self.connection_key else []
        token = query.strip().casefold()
        if token:
            rows = [row for row in rows if token in (row["symbol"] + " " + row["description"]).casefold()]
        return rows

    async def quote(self, symbol):
        self._validate_symbol(symbol)
        if not self.worker:
            row = self.fixture.quote(symbol)
        else:
            key, generation = self._active_connection()
            row = await self._read_market(partial(read_quote, symbol=symbol))
            self._assert_connection(key, generation)
        self._record_quote(row["time_msc"])
        return {**row, "source": self.source, "connection_key": self.connection_key}

    def _record_quote(self, stamp):
        if stamp is not None:
            self.last_quote = max(stamp, self.last_quote or 0)

    def _credentials_identity(self):
        return tuple(self._identity.get(name) for name in ("login", "server", "trade_mode"))

    async def _read_market(self, operation, *, priority=0):
        expected = self._credentials_identity()
        try:
            return await self.mt5_call(partial(guarded_read, expected=expected, operation=operation), priority=priority)
        except MarketError as error:
            if error.code == "mt5_session_changed" and expected == self._credentials_identity():
                self._set_identity({"connected": False})
            raise

    def _active_connection(self):
        if not self.connection_key or not self._identity["connected"]:
            raise MarketError("mt5_disconnected", "The terminal or broker is disconnected.")
        return self.connection_key, self.generation

    def _assert_connection(self, key, generation):
        if key != self.connection_key or generation != self.generation or not self._identity["connected"]:
            raise MarketError("mt5_session_changed", "The terminal session changed while reading market data.")

    @staticmethod
    def _validate_symbol(symbol):
        if not isinstance(symbol, str) or not symbol or len(symbol) > 128 or any(ord(char) < 32 for char in symbol):
            raise MarketError("invalid_symbol", "Provide the instrument's exact symbol.")

    def _channel(self, symbol, timeframe):
        self._validate_symbol(symbol)
        if timeframe not in PERIODS:
            raise MarketError("invalid_timeframe", "Unsupported timeframe.", {"timeframes": list(PERIODS)})
        return self.channels.get((symbol, timeframe))

    def _get_channel(self, symbol, timeframe):
        channel = self._channel(symbol, timeframe)
        if channel is None:
            if len(self.channels) >= 36:
                raise MarketError("channel_limit", "Close an active chart before adding another market feed.")
            channel = self.channels[(symbol, timeframe)] = Channel(symbol, timeframe)
        return channel

    async def bars(self, symbol, timeframe, start=None, end=None, limit=DEFAULT_PAGE, cursor=None, *, live_preview=False):
        channel = self._channel(symbol, timeframe)
        if not 1 <= limit <= HISTORY_LIMIT:
            raise MarketError("invalid_limit", f"Request between 1 and {HISTORY_LIMIT} bars.")
        if isinstance(cursor, str) and cursor.isascii() and cursor.isdecimal() and len(cursor) <= 12:
            cursor = int(cursor)
        if any(value is not None and (type(value) is not int or not 0 <= value < 253_402_300_800) for value in (start, end, cursor)):
            raise MarketError("invalid_range", "Use UTC Unix seconds for the requested range.")
        if start is not None and end is not None and start >= end:
            raise MarketError("invalid_range", "The start time must be before the end time.")
        if cursor is not None:
            end = min(end, cursor) if end is not None else cursor
        if channel is not None:
            async with channel.lock:
                if (live_preview and self.worker and start is None and end is None and limit > DEFAULT_PAGE
                        and channel.generation == self.generation and channel.key == self.connection_key
                        and monotonic() - channel.last_fetched <= 3):
                    rows = await asyncio.to_thread(self.cache.bars, channel.key, symbol, timeframe, None, None, limit + 1)
                    if len(rows) >= limit:
                        return self._response(symbol, timeframe, channel.key, None, None, limit, rows, channel)
                return await self._bars(symbol, timeframe, start, end, limit, channel)
        return await self._bars(symbol, timeframe, start, end, limit)

    async def pine_bars(self, symbol, timeframe, end, limit):
        """Return confirmed secondary bars as of the chart's last closed bar."""
        self._validate_symbol(symbol)
        now = int(self.clock())
        end = min(end, now)
        unit, native, seconds = timeframe_spec(timeframe, fixture=not self.worker)
        if native in PERIODS:
            page = await self.bars(symbol, native, end=end, limit=limit + 1)
            rows, key = page["bars"], page["connection_key"]
        elif not self.worker:
            rows = await asyncio.to_thread(fixture_rows, self.fixture, symbol, unit, native, seconds, end, limit + 1, now)
            key = self.connection_key
        else:
            key, generation = self._active_connection()
            rows = await self._read_market(partial(bars_before, symbol=symbol, timeframe=native, end=end, limit=limit + 1),
                                           priority=25)
            self._assert_connection(key, generation)
        bars = []
        for row in rows:
            closed = interval_end(row["time"], seconds)
            if closed <= end:
                bars.append({
                    "openTime": row["time"] * 1000, "closeTime": closed * 1000,
                    **{field: row[field] for field in ("open", "high", "low", "close")},
                    "volume": row["real_volume"] or row["tick_volume"],
                })
        return {"connection_key": key, "bars": bars[-limit:]}

    async def _bars(self, symbol, timeframe, start, end, limit, channel=None, *, refresh=True):
        key = self.connection_key
        if start is not None and end is not None and start >= end or end == 0:
            rows = []
        elif not self.worker:
            fixture_time = channel.fixture_time if channel else None
            rows = await asyncio.to_thread(self.fixture.bars, symbol, timeframe, start, end, limit + 1, fixture_time)
            # A channel assigns canonical revisions to its small, mutable trailing window.
            if channel and channel.recent:
                rows = [channel.recent.get(row["time"], row) for row in rows]
        elif not key:
            rows = []
        else:
            try:
                if refresh and self._identity["connected"]:
                    if end is None and start is None:
                        if not channel or monotonic() - channel.last_fetched > 3 or limit > DEFAULT_PAGE:
                            await self._refresh_latest(symbol, timeframe, limit + 1)
                            if channel:
                                channel.last_fetched = monotonic()
                    elif not await self._covered_tail(channel, key, start, end, limit + 1):
                        await self._backfill(symbol, timeframe, start, end, limit + 1)
            except MarketError as error:
                if error.code in {"unknown_symbol", "symbol_unavailable"}:
                    raise
            key = self.connection_key
            rows = await asyncio.to_thread(self.cache.bars, key, symbol, timeframe, start, end, limit + 1)
        if rows:
            self.last_bar = max(self.last_bar or 0, rows[-1]["time"])
        return self._response(symbol, timeframe, key, start, end, limit, rows, channel)

    async def _covered_tail(self, channel, key, start, end, limit):
        if start is not None or end is None or not channel or channel.key != key or channel.generation != self.generation:
            return False
        period = PERIODS[channel.timeframe]
        if not channel.recent or not 0 <= max(channel.recent) + period - end <= period * 2:
            return False
        cached = await asyncio.to_thread(self.cache.bars, key, channel.symbol, channel.timeframe, None, end, limit)
        return len(cached) == limit and cached[-1]["time"] + period >= end

    def _response(self, symbol, timeframe, key, start, end, limit, rows, channel=None):
        page = rows[-limit:]
        first = page[0]["time"] if page else None
        last = page[-1]["time"] if page else None
        period = PERIODS[timeframe]
        gaps = sum(b["time"] - a["time"] > period for a, b in zip(page, page[1:]))
        complete = bool(page) and (first <= start + period - 1 if start is not None else len(page) == limit)
        if end is not None:
            complete = complete and last is not None and last + period >= end
        if not self.worker:
            reason = None if complete else "Requested history exceeds the length of the synthetic feed."
        elif not self._identity["connected"]:
            reason = "Showing cached data. Connect MT5 to extend the available history."
        else:
            reason = None if complete else "Coverage depends on broker history, market sessions and MT5 Max bars in chart."
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "bars": page,
            "next_cursor": first if len(rows) > limit else None,
            "coverage": {"start": first, "end": last + period if last is not None else None,
                         "first": first, "last": last, "complete": complete,
                         "requested_start": start, "requested_end": end,
                         "timestamp_gaps": gaps, "reason": reason, "volume": "tick_volume"},
            "watermark": channel.seq if channel else 0,
            "stream_id": channel.stream_id if channel else None,
            "connection_key": key,
        }

    async def _refresh_latest(self, symbol, timeframe, limit):
        key, generation = self._active_connection()
        if limit > HISTORY_CHUNK:
            await self._backfill(symbol, timeframe, None, None, limit)
            limit = HISTORY_CHUNK
        rows, stamp = await self._read_market(partial(
            latest_bars, symbol=symbol, timeframe=timeframe, limit=limit, capture_quote=True
        ), priority=6)
        self._assert_connection(key, generation)
        self._record_quote(stamp)
        return await asyncio.to_thread(self.cache.save_bars, key, symbol, timeframe, rows)

    async def _backfill(self, symbol, timeframe, start, end, limit, *, repair=False):
        key, generation = self._active_connection()
        period = PERIODS[timeframe]
        ceiling = int(self.clock()) + 1
        upper = min(end, ceiling) if end is not None else ceiling
        floor = max(0, upper - period * max(limit * 4, HISTORY_CHUNK))
        lower = max(start, 0) if start is not None else floor
        filled = 0
        reads = 0
        deadline = monotonic() + (5 if repair else 12)
        while upper > lower and (repair or filled < limit) and reads < 80 and monotonic() < deadline:
            boundary = max(lower, upper - period * HISTORY_CHUNK)
            marker = (key, symbol, timeframe, boundary, upper)
            if not repair and self.history_reads.get(marker, 0) > monotonic():
                count = len(await asyncio.to_thread(self.cache.bars, key, symbol, timeframe, boundary, upper, HISTORY_CHUNK + 1))
            else:
                rows = await self._read_market(partial(range_bars, symbol=symbol, timeframe=timeframe, start=boundary, end=upper), priority=25)
                self._assert_connection(key, generation)
                await asyncio.to_thread(self.cache.save_bars, key, symbol, timeframe, rows)
                if len(self.history_reads) >= 256:
                    self.history_reads.pop(next(iter(self.history_reads)))
                self.history_reads[marker] = monotonic() + 20
                count = len(rows)
            filled += count
            upper = boundary
            reads += 1

    def add_closed_listener(self, listener):
        self.listeners.add(listener)
        return lambda: self.listeners.discard(listener)

    def _envelope(self, channel, event, data):
        return {"type": event, "stream_id": channel.stream_id, "seq": channel.seq,
                "emitted_at_utc": datetime.now(timezone.utc).isoformat(), "payload": data}

    def _start_channel(self, channel):
        if not channel.task:
            channel.task = asyncio.create_task(self._poll(channel))

    def _unsubscribe(self, channel):
        if channel.queues or channel.watchers:
            return
        if channel.task:
            channel.task.cancel()
        self.channels.pop((channel.symbol, channel.timeframe), None)

    async def subscribe(self, symbol, timeframe):
        channel = self._get_channel(symbol, timeframe)
        queue = asyncio.Queue(maxsize=80)
        channel.queues.add(queue)
        try:
            async with channel.lock:
                if not self.worker and channel.fixture_time is None:
                    channel.fixture_time = int(self.clock())
                snapshot = await self._bars(symbol, timeframe, None, None, DEFAULT_PAGE, channel)
                if channel.generation == -1 and snapshot["bars"]:
                    channel.generation, channel.key = self.generation, snapshot["connection_key"]
                    channel.recent = {bar["time"]: bar for bar in snapshot["bars"][-8:]}
                queue.put_nowait(self._envelope(channel, "snapshot", snapshot))
        except BaseException:
            channel.queues.discard(queue)
            self._unsubscribe(channel)
            raise
        self._start_channel(channel)

        def unsubscribe():
            if queue in channel.queues:
                channel.queues.remove(queue)
                self._unsubscribe(channel)

        return queue, unsubscribe

    async def watch(self, symbol, timeframe):
        if not self.worker:
            self.fixture.quote(symbol)
        channel = self._get_channel(symbol, timeframe)
        channel.watchers += 1
        self._start_channel(channel)
        held = True

        def unsubscribe():
            nonlocal held
            if held:
                held = False
                channel.watchers -= 1
                self._unsubscribe(channel)

        return unsubscribe

    async def _broadcast(self, channel, event, data):
        channel.seq += 1
        message = self._envelope(channel, event, data)
        resync = None
        for queue in tuple(channel.queues):
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                if resync is None:
                    snapshot = data if event == "snapshot" else await self._bars(
                        channel.symbol, channel.timeframe, None, None, DEFAULT_PAGE, channel, refresh=False
                    )
                    resync = self._envelope(channel, "snapshot", snapshot)
                queue.put_nowait(resync)
            else:
                queue.put_nowait(message)

    async def _poll(self, channel):
        while True:
            started = perf_counter()
            try:
                async with channel.lock:
                    if self._identity["connected"]:
                        await self._poll_once(channel)
                    elif not channel.reported_disconnected:
                        channel.reported_disconnected = True
                        await self._broadcast(channel, "connection", {
                            **await self.status(), "symbol": channel.symbol, "timeframe": channel.timeframe,
                        })
            except MarketError as error:
                self.last_problem = error.message
            except Exception:
                LOG.exception("Market polling failed for %s %s", channel.symbol, channel.timeframe)
            channel.last_poll_ms = round((perf_counter() - started) * 1000, 2)
            await asyncio.sleep(max(0.1, self.poll_interval - (perf_counter() - started)))

    async def _poll_once(self, channel):
        symbol, timeframe = channel.symbol, channel.timeframe
        period = PERIODS[timeframe]
        key, generation = self._active_connection()
        previous_latest = max(channel.recent, default=None)
        new_stream = channel.generation != generation or key != channel.key or channel.reported_disconnected
        if self.worker:
            initial_size = DEFAULT_PAGE + 1 if monotonic() - channel.last_fetched > 3 else 8
            rows = await self._refresh_latest(symbol, timeframe, initial_size if new_stream else 8)
        else:
            channel.fixture_time = max(channel.fixture_time or 0, int(self.clock()))
            rows = self.fixture.bars(symbol, timeframe, None, None, 8, channel.fixture_time)
            self._record_quote(channel.fixture_time * 1000)
            for index, row in enumerate(rows):
                previous = channel.recent.get(row["time"])
                if previous:
                    if previous["is_closed"] and not row["is_closed"]:
                        rows[index] = previous
                        continue
                    changed = any(row[field] != previous[field] for field in BAR_VALUES)
                    row["revision"] = previous["revision"] + int(changed)
        channel.last_fetched = monotonic()
        latest = rows[-1]["time"] if rows else None
        gap_size = latest - previous_latest if latest is not None and previous_latest is not None else 0
        if self.worker and (new_stream or gap_size > period) and gap_size and key == channel.key:
            await self._backfill(symbol, timeframe, previous_latest, latest + 1, HISTORY_CHUNK, repair=True)
            rows = await asyncio.to_thread(self.cache.bars, key, symbol, timeframe, None, None, 8)
        self._assert_connection(key, generation)
        if latest is not None:
            self.last_bar = max(self.last_bar or 0, latest)
        prior = channel.recent
        channel.recent = {row["time"]: row for row in rows[-8:]}
        channel.key, channel.generation = key, generation
        channel.timestamp_gaps = sum(b["time"] - a["time"] > period for a, b in zip(rows, rows[1:]))
        if new_stream or gap_size > period:
            channel.reported_disconnected = False
            channel.stream_id, channel.seq = uuid4().hex, 0
            if channel.queues:
                snapshot = await self._bars(symbol, timeframe, None, None, DEFAULT_PAGE, channel, refresh=False)
                await self._broadcast(channel, "snapshot", {**snapshot, "watermark": 1})
            return
        for row in rows:
            old = prior.get(row["time"])
            if old is not None and all(old[field] == row[field] for field in BAR_VALUES):
                continue
            if row["is_closed"] and old and not old["is_closed"]:
                event = "bar.closed"
                lag = self.clock() - row["time"] - period
                if lag < 0:
                    # A provider can roll before our broker-adjusted clock.
                    # Keep the transition observable on the next poll.
                    channel.recent[row["time"]] = old
                    continue
                if lag <= max(10, self.poll_interval * 3):
                    self._notify_closed(channel, row)
            elif row["is_closed"] and (old or row["time"] < (previous_latest or 0)):
                event = "bar.corrected"
            else:
                event = "bar.updated"
            await self._broadcast(channel, event, {"symbol": symbol, "timeframe": timeframe, "connection_key": key, "bar": row})

    def _notify_closed(self, channel, row):
        for listener in tuple(self.listeners):
            task = asyncio.create_task(listener(channel.symbol, channel.timeframe, row.copy(), channel.key))
            self.listener_tasks.add(task)
            task.add_done_callback(self._listener_done)

    def _listener_done(self, task):
        self.listener_tasks.discard(task)
        if not task.cancelled() and (error := task.exception()):
            LOG.error("Closed-bar subscriber failed", exc_info=error)

    async def ticks(self, symbol, start_msc, end_msc, limit=100_000):
        self._validate_symbol(symbol)
        if not 0 <= start_msc < end_msc < 253_402_300_800_000 or not 1 <= limit <= 200_000:
            raise MarketError("invalid_tick_range", "Use an increasing UTC millisecond range and request at most 200,000 ticks.")
        key = self.connection_key
        if not self.worker:
            rows, complete, reason = await asyncio.to_thread(self.fixture.ticks, symbol, start_msc, end_msc, limit)
        else:
            if self._identity["connected"]:
                try:
                    await self._capture_ticks(symbol, start_msc, end_msc, limit + 1)
                except MarketError as error:
                    if error.code in {"unknown_symbol", "symbol_unavailable"}:
                        raise
            rows, complete, reason = await asyncio.to_thread(self.cache.ticks, key, symbol, start_msc, end_msc, limit + 1)
            rows = rows[:limit]
            if not complete and not reason:
                reason = "Tick coverage is incomplete or unverified. Reduce the range or check the available broker history."
        return {"ticks": rows, "connection_key": key,
                "coverage": {"complete": complete, "start_msc": start_msc, "end_msc": end_msc, "reason": reason}}

    async def _capture_ticks(self, symbol, start, end, limit):
        key, generation = self._active_connection()
        upper = min(end, int(self.clock() * 1000))
        selected = 0
        for index, lower in enumerate(range(start, upper, TICK_CHUNK_MSC)):
            if selected >= limit or index >= MAX_TICK_CHUNKS:
                return
            stop = min(upper, lower + TICK_CHUNK_MSC)
            existing, complete, reason = await asyncio.to_thread(self.cache.ticks, key, symbol, lower, stop, limit - selected)
            if complete or reason:
                selected += len(existing)
                continue
            overlap = max(0, lower - 1_000)
            fetched = sorted(await self._read_market(partial(
                range_ticks, symbol=symbol, start_msc=overlap, end_msc=stop
            ), priority=30), key=lambda tick: tick["time_msc"])
            self._assert_connection(key, generation)
            ticks = [tick for tick in fetched if tick["time_msc"] >= lower]
            if len(ticks) > limit - selected:
                # Truncate on a timestamp boundary so an incomplete occurrence group is never persisted.
                cutoff = ticks[limit - selected]["time_msc"]
                ticks = [tick for tick in fetched if tick["time_msc"] < cutoff]
                if cutoff > lower:
                    await asyncio.to_thread(self.cache.save_ticks, key, symbol, lower, cutoff, ticks, False, "tick_limit", overlap)
                return
            minutes = {tick["time_msc"] // 60_000 * 60 for tick in ticks if tick["bid"] > 0 and tick["ask"] > 0}
            bars = await self._read_market(partial(
                range_bars, symbol=symbol, timeframe="M1", start=lower // 60_000 * 60,
                end=(stop + 59_999) // 60_000 * 60,
            ), priority=30)
            self._assert_connection(key, generation)
            # A terminal response alone cannot attest to continuity. Require usable
            # quotes for observed market minutes and evidence near both interval edges.
            complete = bool(ticks) and ticks[0]["time_msc"] - lower < 60_000 and stop - ticks[-1]["time_msc"] <= 60_000
            complete = complete and bool(bars) and all(bar["time"] in minutes for bar in bars)
            await asyncio.to_thread(self.cache.save_ticks, key, symbol, lower, stop, fetched, complete,
                                    None if complete else "unverified", overlap)
            selected += len(ticks)


__all__ = ["Market", "MarketError", "PERIODS"]
