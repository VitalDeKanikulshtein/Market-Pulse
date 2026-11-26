"""Deterministic event-time engine, independent of transport, database and UI."""
import hashlib
import math
from collections import deque
from dataclasses import dataclass

from app.models import Anomaly, Bar, Trade

from .statistics import evidence


@dataclass(frozen=True)
class AnalyticsConfig:
    windows: tuple[int, ...] = (30,)
    min_observations: int = 20
    baseline_size: int = 120
    sensitivity: str = "balanced"
    cooldown: int = 60

    def __post_init__(self):
        if not self.windows or any(w not in (10, 30, 60) for w in self.windows):
            raise ValueError("Окна должны быть 10, 30 или 60 секунд")
        if not 8 <= self.min_observations <= self.baseline_size:
            raise ValueError("Недостаточный размер истории")
        if self.sensitivity not in ("quiet", "balanced", "sensitive"):
            raise ValueError("Неизвестная чувствительность")


class AnalyticsEngine:
    def __init__(self, security_id: str, config: AnalyticsConfig | None = None):
        self.security_id = security_id
        self.config = config or AnalyticsConfig()
        self.current: Bar | None = None
        self.bars: deque[Bar] = deque(maxlen=3600)
        self.price_bars: deque[Bar] = deque(maxlen=3600)
        self.events: deque[Anomaly] = deque(maxlen=2000)
        self.history = {(w, k): deque(maxlen=self.config.baseline_size)
                        for w in self.config.windows for k in ("volume", "frequency", "momentum")}
        self.cooldowns: dict[tuple[int, str], int] = {}
        self.origin: int | None = None
        self.last_ts = -1
        self.late_trades = 0
        self.accepted = 0

    def ingest(self, trade: Trade) -> list[Anomaly]:
        if trade.security_id != self.security_id or trade.ts_ms < self.last_ts:
            self.late_trades += 1
            return []
        if not (trade.price.is_finite() and trade.price > 0 and math.isfinite(trade.volume)
                and trade.volume > 0):
            return []
        self.last_ts = trade.ts_ms
        self.accepted += 1
        second = trade.ts_ms // 1000
        if self.current is not None and second < self.current.second:
            self.late_trades += 1
            self.accepted -= 1
            return []
        found: list[Anomaly] = []
        if self.current is not None and second > self.current.second:
            # A long market closure is not thousands of artificial zero windows.
            gap = second - self.current.second
            if gap > 300:
                found.extend(self._finish())
                self.bars.clear()
                for series in self.history.values():
                    series.clear()
                self.origin = None
                self.current = None
            else:
                while self.current.second < second:
                    previous = self.current
                    found.extend(self._finish())
                    self.current = Bar(previous.second + 1, previous.close, previous.close,
                                       previous.close, previous.close)
        if self.current is None:
            p = float(trade.price)
            self.current = Bar(second, p, p, p, p)
            self.origin = second
        if not self.current.count:
            # An empty second carries the last close for time windows, but its first
            # actual trade defines OHLC. A stale carried price is not a fresh open.
            p = float(trade.price)
            self.current = Bar(second, p, p, p, p)
        self.current.add(trade)
        return found

    def chart_bars(self) -> list[Bar]:
        """Observed seconds across statistical resets, including the unfinished second."""
        result = list(self.price_bars)
        if self.current is not None and self.current.count:
            result.append(self.current)
        return result

    def advance(self, ts_ms: int) -> list[Anomaly]:
        """Close completed seconds during a quiet live interval, using an explicit event-time watermark."""
        if self.current is None:
            return []
        found = []
        # Bound idle catch-up; no synthetic history after a prolonged disconnect.
        target = min(ts_ms // 1000, self.current.second + 300)
        while self.current.second < target:
            previous = self.current
            found.extend(self._finish())
            self.current = Bar(previous.second + 1, previous.close, previous.close,
                               previous.close, previous.close)
        return found

    def _finish(self) -> list[Anomaly]:
        assert self.current is not None
        self.bars.append(self.current)
        if self.current.count:
            self.price_bars.append(self.current)
        result = []
        bars = list(self.bars)
        for window in self.config.windows:
            if len(bars) < window:
                continue
            subset = bars[-window:]
            count = sum(b.count for b in subset)
            observed = [b for b in subset if b.count]
            first = observed[0].open if observed else subset[0].open
            values = {"volume": sum(b.volume for b in subset), "frequency": float(count),
                      "momentum": abs(math.log(subset[-1].close / first)) * 100}
            signed = (subset[-1].close / first - 1) * 100
            for kind, value in values.items():
                history = self.history[window, kind]
                enough_trades = count >= (2 if kind == "momentum" else 1)
                if enough_trades and len(history) >= self.config.min_observations:
                    proof = evidence(value, list(history), logarithmic=kind != "momentum")
                    threshold = {"quiet": 7.0, "balanced": 5.5, "sensitive": 3.5}[self.config.sensitivity]
                    key = (window, kind)
                    if (proof.usable and value > proof.percentile and proof.z >= threshold
                            and self.current.second - self.cooldowns.get(key, -10**12) >= self.config.cooldown):
                        metrics = {"current": value, "typical": proof.median, "ratio": proof.ratio,
                                   "robust_z": proof.z, "percentile_97_5": proof.percentile,
                                   "observations": len(history), "trades": count,
                                   "price_change_pct": signed}
                        if kind == "volume":
                            detail = f"объём {value:,.0f} лот.; медиана {proof.median:,.1f} лот."
                        elif kind == "frequency":
                            detail = (f"{count} сделок ({count / window:.1f}/с); "
                                      f"медиана {proof.median:.1f} сделок за окно; "
                                      f"средняя сделка {values['volume'] / count:.1f} лот.")
                        else:
                            detail = (f"цена {signed:+.3f}%; типичный модуль лог-доходности "
                                      f"{proof.median:.4f}%; {count} сделок")
                        ts = (self.current.second + 1) * 1000
                        event_id = hashlib.sha256(
                            f"{self.security_id}:{ts}:{window}:{kind}".encode()).hexdigest()[:20]
                        result.append(Anomaly(event_id, self.security_id, ts, kind, proof.score, window,
                                              self.current.close,
                                              f"За {window} с: {detail}. Robust Z = {proof.z:.2f}; "
                                              f"сравнение с {len(history)} предыдущими окнами.", metrics))
                        self.cooldowns[key] = self.current.second
                # Compare before inserting the current sample. Fixed event-time grid, no look-ahead.
                if (enough_trades and self.origin is not None
                        and (self.current.second - self.origin + 1) % window == 0):
                    history.append(value)
        self.events.extend(result)
        return result

    def readiness(self) -> dict:
        result = {}
        for window in self.config.windows:
            detectors = {}
            for kind in ("volume", "frequency", "momentum"):
                history = self.history[window, kind]
                state = "warming"
                if len(history) >= self.config.min_observations:
                    state = "ready" if evidence(0, list(history), logarithmic=kind != "momentum").usable else "flat"
                detectors[kind] = {"observations": len(history), "required": self.config.min_observations,
                                   "ready": state == "ready", "state": state}
            result[str(window)] = {**detectors["volume"], "detectors": detectors}
        return result

