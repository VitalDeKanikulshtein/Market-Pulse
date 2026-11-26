"""Single local workspace controller. Sources feed the same event-time analytics engine."""
import asyncio
import bisect
import json
import logging
import math
import time
from contextlib import suppress
from dataclasses import asdict
from decimal import Decimal

import httpx

from app.analytics import AnalyticsConfig, AnalyticsEngine
from app.analytics.imbalance import ImbalanceDetector
from app.cassandra.auth import TokenManager
from app.cassandra.client import MarketClient
from app.cassandra.normalizer import normalize_trade
from app.cassandra.orderbook import OrderBook
from app.cassandra.signalr import SignalRHub
from app.config import Settings
from app.models import Instrument
from app.replay.demo import INSTRUMENTS, WARMUP, generate_demo
from app.storage.database import Database

log = logging.getLogger(__name__)


class PulseService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.db = Database(settings.database)
        self.config = AnalyticsConfig()
        self.instrument = INSTRUMENTS["SBER@TQBR"]
        self.engine = AnalyticsEngine(self.instrument.security_id, self.config)
        self.book = OrderBook(self.instrument.security_id)
        self.book_detector = ImbalanceDetector(self.instrument.security_id)
        self.book_status = "Ожидание LIVE"
        self.mode = "DEMO"
        self.synthetic = True
        self.state, self.message = "paused", "DEMO готово · синтетическая сессия"
        self.dataset = []
        self.timestamps = []
        self.book_records = []
        self.book_position = 0
        self.position = 0
        self.current_ms = 0
        self.speed = 12.0
        self.playing = False
        self.session_id = ""
        self.change_pct: float | None = None
        self.invalid_messages = 0
        self.version = 0
        self._task: asyncio.Task | None = None
        self._http = httpx.AsyncClient(timeout=15, follow_redirects=False)
        self.auth = TokenManager(settings, self._http)
        self.market = MarketClient(settings.api_url, self.auth, self._http)
        self._lock = asyncio.Lock()
        self._reconnected = False
        self._primary_visible = True
        self.additional_services: dict[str, PulseService] = {}
        self._workspace_lock = asyncio.Lock()

    def tracked_services(self) -> dict[str, "PulseService"]:
        primary = {self.instrument.security_id: self} if self._primary_visible else {}
        return {**primary, **self.additional_services}

    async def remove_instrument(self, security_id: str):
        async with self._workspace_lock:
            if self._primary_visible and security_id == self.instrument.security_id:
                self._primary_visible = False
                if self.mode == "LIVE":
                    await self._stop()
                self.engine = AnalyticsEngine(security_id, self.config)
                self.book.reset()
            elif security_id in self.additional_services:
                await self.additional_services.pop(security_id).shutdown()
            if not self.tracked_services():
                await self._stop()
                self.dataset, self.timestamps, self.book_records = [], [], []
                self.session_id = ""
                self.current_ms = self.position = 0
                self.state, self.message = "idle", "Нет подписок"
            self.version += 1

    async def clear_instruments(self):
        """Stop subscriptions; archive and authentication are intentionally retained."""
        await self.clear_additional()
        await self.remove_instrument(self.instrument.security_id)

    async def restore_demo_instruments(self, symbols: list[str]):
        """Restore the exact watchlist, including an explicitly saved empty list."""
        if self.mode != "DEMO":
            return
        if not symbols:
            await self.clear_instruments()
            return
        await self.set_additional_instruments(symbols)
        for symbol in set(self.tracked_services()) - set(symbols):
            await self.remove_instrument(symbol)

    async def clear_additional(self):
        async with self._workspace_lock:
            children, self.additional_services = self.additional_services, {}
            await asyncio.gather(*(child.shutdown() for child in children.values()))

    async def set_additional_instruments(self, instruments: list[str | Instrument]):
        """One isolated stream/engine per symbol, one shared rotating authentication pair.

        LIVE accepts metadata obtained from Security API, never the DEMO catalogue.
        Removing a symbol cancels and awaits its subscriptions before releasing it.
        """
        if instruments and not self.tracked_services() and self.mode != "REPLAY":
            if len({i.security_id if isinstance(i, Instrument) else i for i in instruments}) > 16:
                raise ValueError("Максимум 16 инструментов в рабочем пространстве")
            first = instruments[0]
            if self.mode == "LIVE":
                if not isinstance(first, Instrument):
                    raise ValueError("Для LIVE выберите инструмент из справочника Cassandra")
                await self.live(first)
            else:
                await self.demo(first.security_id if isinstance(first, Instrument) else first)
            return await self.set_additional_instruments(instruments[1:])
        async with self._workspace_lock:
            if self.mode == "REPLAY" and instruments:
                raise ValueError("В записи доступен один инструмент. Переключитесь в DEMO или LIVE.")
            requested = {}
            for value in instruments:
                if self.mode == "LIVE" and not isinstance(value, Instrument):
                    raise ValueError("Для LIVE выберите инструмент из справочника Cassandra")
                instrument = value if isinstance(value, Instrument) else INSTRUMENTS[value]
                if not self._primary_visible or instrument.security_id != self.instrument.security_id:
                    requested[instrument.security_id] = instrument
            if len(requested) > (15 if self._primary_visible else 16):
                raise ValueError("Максимум 16 инструментов в рабочем пространстве")
            for security_id in set(self.additional_services) - requested.keys():
                await self.additional_services.pop(security_id).shutdown()
            for security_id, instrument in requested.items():
                if security_id in self.additional_services:
                    continue
                child = PulseService(self.settings)
                child.auth, child.market = self.auth, self.market
                child.config = self.config
                try:
                    if self.mode == "LIVE":
                        await child.live(instrument)
                    else:
                        await child.demo(security_id)
                        if child.current_ms != self.current_ms:
                            await child._seek(self.current_ms)
                        child.playing = self.playing
                        child.state = "playing" if self.playing else "paused"
                    child.speed = self.speed
                    self.additional_services[security_id] = child
                except BaseException:
                    await child.shutdown()
                    raise
            self.version += 1

    def set_speed(self, value: float):
        self.speed = max(1, min(60, float(value)))
        for worker in self.tracked_services().values():
            worker.speed = max(1, min(60, float(value)))
        self.version += 1

    async def startup(self):
        await self.demo(self.instrument.security_id)

    async def login(self, email: str, password: str):
        candidate = TokenManager(self.settings, self._http)
        await candidate.login(email, password)
        # Commit only validated credentials. Existing connections keep their manager until source switch.
        self.auth = candidate
        self.market = MarketClient(self.settings.api_url, candidate, self._http)
        for child in self.additional_services.values():
            child.auth, child.market = self.auth, self.market

    async def _stop(self):
        self.playing = False
        if self._task:
            self._task.cancel()
            with suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def shutdown(self):
        await self.clear_additional()
        await self._stop()
        await self._http.aclose()

    async def logout(self):
        await self.clear_additional()
        await self._stop()
        await self.auth.logout()
        self.market = MarketClient(self.settings.api_url, self.auth, self._http)
        await self.demo("SBER@TQBR")

    async def clear_archive(self) -> int:
        async with self._workspace_lock:
            async with self._lock:
                active = tuple(w.session_id for w in self.tracked_services().values() if w.session_id)
                return await asyncio.to_thread(self.db.clear_history, active)

    async def reset_history(self):
        # Wait for shielded stream writes before removing their archive rows.
        await self.clear_additional()
        await self._stop()
        async with self._lock:
            await asyncio.to_thread(self.db.clear_history)
            self.instrument = INSTRUMENTS["SBER@TQBR"]
            self._primary_visible = True
            self.engine = AnalyticsEngine(self.instrument.security_id, self.config)
            self.book = OrderBook(self.instrument.security_id)
            self.book_detector = ImbalanceDetector(self.instrument.security_id, self.config.sensitivity)
            self.dataset, self.timestamps, self.book_records = [], [], []
            self.position = self.book_position = self.current_ms = 0
            self.session_id = ""
            self.change_pct = None
            self.mode, self.synthetic, self.state = "DEMO", True, "paused"
            self.message = "История очищена"
            self.version += 1

    async def demo(self, security_id: str):
        if security_id not in INSTRUMENTS:
            raise ValueError("Инструмент отсутствует в DEMO")
        await self.clear_additional()
        async with self._lock:
            await self._stop()
            self.instrument = INSTRUMENTS[security_id]
            self._primary_visible = True
            self.dataset = await asyncio.to_thread(generate_demo, security_id)
            sessions = await asyncio.to_thread(self.db.sessions)
            existing = next((s for s in sessions if s["source"] == "DEMO" and s["security_id"] == security_id
                             and s["count"] == len(self.dataset)), None)
            if existing:
                self.session_id = existing["id"]
            else:
                self.session_id = await asyncio.to_thread(self.db.create_session, security_id,
                                                         "DEMO", asdict(AnalyticsConfig()))
                engine = AnalyticsEngine(security_id)
                events = await asyncio.to_thread(lambda: [e for t in self.dataset for e in engine.ingest(t)])
                await asyncio.to_thread(self.db.append, self.session_id, self.dataset, events)
            self.mode, self.synthetic = "DEMO", True
            self.change_pct = None
            self.book_records = []
            self.timestamps = [t.ts_ms for t in self.dataset]
            await self._seek(self.dataset[0].ts_ms + WARMUP * 1000)
            self.message = "Синтетическая сессия · демо готово к запуску"
            self._task = asyncio.create_task(self._replay_loop())

    async def load_session(self, session_id: str):
        async with self._lock:
            sessions = await asyncio.to_thread(self.db.sessions)
            session = next((s for s in sessions if s["id"] == session_id), None)
            if not session or not session["count"]:
                raise ValueError("В сессии ещё нет сделок")
            if session["count"] > 200_000:
                raise ValueError("Для интерактивного повтора выберите сессию до 200 000 сделок")
            await self.clear_additional()
            await self._stop()
            self.dataset = await asyncio.to_thread(self.db.read, session_id)
            self._primary_visible = True
            self.book_records = await asyncio.to_thread(self.db.read_books, session_id)
            self.session_id = session_id
            metadata = json.loads(session["config"]).get("instrument")
            if metadata:
                self.instrument = Instrument(**{**metadata, "price_step": Decimal(metadata["price_step"])})
            else:
                self.instrument = INSTRUMENTS[session["security_id"]]
            self.timestamps = [t.ts_ms for t in self.dataset]
            self.mode, self.synthetic = "REPLAY", session["source"] == "DEMO"
            self.change_pct = None
            await self._seek(self.timestamps[0])
            self.message = "Запись загружена · нажмите воспроизведение"
            self._task = asyncio.create_task(self._replay_loop())

    async def seek(self, fraction: float):
        if self.mode == "LIVE" or not self.timestamps:
            return
        async with self._lock:
            target = self.timestamps[0] + max(0, min(1, fraction)) * (self.timestamps[-1] - self.timestamps[0])
            await self._seek(int(target))
        await asyncio.gather(*(child.seek(fraction) for child in list(self.additional_services.values())))

    async def _seek(self, target: int):
        self.playing = False
        self.state, self.message = "loading", "Пересчёт истории…"
        position = bisect.bisect_right(self.timestamps, target)
        config, instrument = self.config, self.instrument

        def build():
            engine = AnalyticsEngine(instrument.security_id, config)
            for trade in self.dataset[:position] if self._primary_visible else []:
                engine.ingest(trade)
            engine.advance(target)
            book = OrderBook(instrument.security_id)
            detector = ImbalanceDetector(instrument.security_id, config.sensitivity)
            book_position = 0
            for record in self.book_records:
                if record["ts_ms"] > target:
                    break
                if record["snapshot"]:
                    book.reset()
                    detector = ImbalanceDetector(instrument.security_id, config.sensitivity)
                if book.apply(record["payload"]):
                    bid, ask = book.totals()
                    nearest = bisect.bisect_right(self.timestamps, record["ts_ms"]) - 1
                    price = float(self.dataset[max(0, nearest)].price)
                    engine.events.extend(detector.update(record["ts_ms"], bid, ask, price))
                book_position += 1
            return engine, book, detector, book_position

        self.engine, self.book, self.book_detector, self.book_position = await asyncio.to_thread(build)
        self.position, self.current_ms = position, target
        self.state = "paused"
        self.message = "Воспроизведение на паузе · расчёт выполнен до выбранного момента"
        self.version += 1

    async def configure(self, window: int, sensitivity: str):
        async with self._lock:
            self.config = AnalyticsConfig(windows=(window,), sensitivity=sensitivity)
            if self.mode == "LIVE":
                self.engine = AnalyticsEngine(self.instrument.security_id, self.config)
                self.book_detector = ImbalanceDetector(self.instrument.security_id, sensitivity)
            else:
                await self._seek(self.current_ms)
            self.version += 1
        await asyncio.gather(*(child.configure(window, sensitivity)
                               for child in list(self.additional_services.values())))

    def toggle_play(self):
        if self.mode == "LIVE":
            return
        if self.position >= len(self.dataset):
            return
        self.playing = not self.playing
        self.state = "playing" if self.playing else "paused"
        for child in self.additional_services.values():
            child.playing = self.playing and child.position < len(child.dataset)
            child.state = "playing" if child.playing else "paused"
            child.version += 1
        self.version += 1

    async def _replay_loop(self):
        last = time.monotonic()
        while True:
            await asyncio.sleep(0.1)
            now = time.monotonic()
            elapsed, last = now - last, now
            if not self.playing or self._lock.locked():
                continue
            async with self._lock:
                self.current_ms = min(self.timestamps[-1] + 1, self.current_ms + int(elapsed * self.speed * 1000))
                target = bisect.bisect_right(self.timestamps, self.current_ms)
                for trade in self.dataset[self.position:target] if self._primary_visible else []:
                    self.engine.ingest(trade)
                self.position = target
                if self._primary_visible:
                    self.engine.advance(self.current_ms)
                while self.book_position < len(self.book_records):
                    record = self.book_records[self.book_position]
                    if record["ts_ms"] > self.current_ms:
                        break
                    if record["snapshot"]:
                        self.book.reset()
                        self.book_detector = ImbalanceDetector(self.instrument.security_id, self.config.sensitivity)
                    if self.book.apply(record["payload"]):
                        bid, ask = self.book.totals()
                        nearest = max(0, bisect.bisect_right(self.timestamps, record["ts_ms"]) - 1)
                        self.engine.events.extend(self.book_detector.update(
                            record["ts_ms"], bid, ask, float(self.dataset[nearest].price)))
                    self.book_position += 1
                self.version += 1
                if self.position == len(self.dataset):
                    self.playing, self.state = False, "finished"
                    self.message = "Сессия завершена · можно перемотать и повторить"

    async def live(self, instrument: Instrument):
        await self.clear_additional()
        async with self._lock:
            await self._stop()
            self.instrument = instrument
            self._primary_visible = True
            self.engine = AnalyticsEngine(instrument.security_id, self.config)
            self.book = OrderBook(instrument.security_id)
            self.book_detector = ImbalanceDetector(instrument.security_id, self.config.sensitivity)
            self.dataset, self.timestamps, self.book_records = [], [], []
            self.mode, self.synthetic = "LIVE", False
            self.change_pct = None
            self.current_ms = 0
            self._reconnected = False
            self.book_status = "Подключение"
            self.session_id = await asyncio.to_thread(self.db.create_session, instrument.security_id, "LIVE",
                                                     {**asdict(self.config), "instrument": asdict(instrument)
                                                      | {"price_step": str(instrument.price_step)}})
            self._task = asyncio.create_task(self._live_loop())

    def _status(self, state: str, message: str):
        self.state, self.message = state, message
        self.version += 1

    def _reset_ticks(self):
        self._reconnected = True

    async def _live_loop(self):
        tick = SignalRHub(self.market, "/hubs/tick", self.instrument.security_id, self._on_tick,
                          self._status, self._reset_ticks, self.settings.stale_seconds)
        tasks = [asyncio.create_task(tick.run())]
        async def display_clock():
            while True:
                await asyncio.sleep(1)
                self.version += 1  # let idle activity decay; do not fabricate trades or detector observations
        tasks.append(asyncio.create_task(display_clock()))
        if self.settings.order_book:
            def book_status(state, message):
                self.book_status = message
            tasks.append(asyncio.create_task(SignalRHub(
                self.market, "/hubs/orderBook", self.instrument.security_id, self._on_book,
                book_status, self._reset_book, self.settings.stale_seconds).run()))
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def _reset_book(self):
        self.book.reset()
        self._book_first = True
        self.book_detector = ImbalanceDetector(self.instrument.security_id, self.config.sensitivity)

    async def _on_tick(self, target: str, payload: object) -> bool:
        if target == "ChangePrice":
            if isinstance(payload, dict) and isinstance(payload.get("p"), (int, float)):
                p = float(payload["p"])
                if math.isfinite(p):
                    self.change_pct = p
            return False
        if not isinstance(payload, list):
            self.invalid_messages += 1
            return False
        trades = [t for raw in payload if (t := normalize_trade(raw, self.instrument, self.settings.time_mode))]
        self.invalid_messages += len(payload) - len(trades)
        trades.sort(key=lambda t: t.ts_ms)
        if self._reconnected:
            # Server sends recent history again. No trade ID exists: conservatively discard the boundary ms.
            trades = [t for t in trades if t.ts_ms > self.engine.last_ts]
            self._reconnected = not bool(trades)
        else:
            trades = [t for t in trades if t.ts_ms >= self.engine.last_ts]
        if not trades:
            return False
        async with self._lock:
            events = [e for trade in trades for e in self.engine.ingest(trade)]
            self.current_ms = trades[-1].ts_ms
            self.version += 1
            # Shield persistence and await it on cancellation before swapping sources.
            write = asyncio.create_task(asyncio.to_thread(self.db.append, self.session_id, trades, events))
            try:
                await asyncio.shield(write)
            except asyncio.CancelledError:
                await write
                raise
        return True

    async def _on_book(self, target: str, payload: object) -> bool:
        if not self.book.apply(payload):
            self.invalid_messages += 1
            return False
        # Books have no exchange timestamp: record the receive UTC instant explicitly for deterministic replay.
        ts_ms = int(time.time() * 1000)
        bid, ask = self.book.totals()
        price = self.engine.current.close if self.engine.current else 0
        events = self.book_detector.update(ts_ms, bid, ask, price)
        self.engine.events.extend(events)
        write = asyncio.create_task(asyncio.to_thread(self.db.append_book, self.session_id, ts_ms,
                                                      getattr(self, "_book_first", True),
                                                      payload, events))
        self._book_first = False
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await write
            raise
        self.version += 1
        return True

    def snapshot(self) -> dict:
        if not self._primary_visible and self.additional_services:
            return next(iter(self.additional_services.values())).snapshot()
        bars = list(self.engine.bars)
        current = self.engine.current
        recent = bars[-self.config.windows[0]:]
        if self.mode == "LIVE":
            cutoff = int(time.time()) - self.config.windows[0]
            recent = [b for b in bars if b.second >= cutoff]
            if current and current.second >= cutoff:
                recent.append(current)
        return {"mode": self.mode, "synthetic": self.synthetic, "state": self.state, "message": self.message,
                "instrument": self.instrument.security_id if self._primary_visible else "", "price": current.close if current else None,
                "change_pct": self.change_pct, "volume": sum(b.volume for b in recent),
                "frequency": sum(b.count for b in recent) / self.config.windows[0],
                "events": len(self.engine.events), "readiness": self.engine.readiness(),
                "invalid_messages": self.invalid_messages, "late_trades": self.engine.late_trades,
                "session_id": self.session_id, "current_ms": self.current_ms}

