import math
from dataclasses import dataclass, field


class SequenceGap(Exception):
    pass


@dataclass
class OrderBook:
    security_id: str
    sequence: int | None = None
    asks: dict[float, float] = field(default_factory=dict)
    bids: dict[float, float] = field(default_factory=dict)
    # PDF documents increasing i, but does NOT establish consecutive i. Opt-in strictness.
    strict_sequence: bool = False
    max_levels: int = 50000

    def reset(self):
        self.sequence = None
        self.asks.clear()
        self.bids.clear()

    def apply(self, payload: object) -> bool:
        if not isinstance(payload, dict) or payload.get("s") != self.security_id:
            return False
        i, asks, bids = payload.get("i"), payload.get("a"), payload.get("b")
        if isinstance(i, bool) or not isinstance(i, int) or not isinstance(asks, list) or not isinstance(bids, list):
            return False
        if self.sequence is not None and i <= self.sequence:
            return False
        if self.strict_sequence and self.sequence is not None and i != self.sequence + 1:
            self.reset()
            raise SequenceGap("Пропуск последовательности; нужен новый снимок")
        try:
            normalized = []
            for side in (asks, bids):
                levels = []
                for level in side:
                    p, v = float(level["p"]), float(level["l"]["v"])
                    if not (math.isfinite(p) and p > 0 and p.is_integer() and math.isfinite(v) and v >= 0):
                        return False
                    levels.append((p, v))
                normalized.append(levels)
        except (KeyError, TypeError, ValueError, OverflowError):
            return False
        # Validate the whole delta before mutating any level.
        if self.sequence is None:
            self.asks, self.bids = {}, {}
        for book, levels in zip((self.asks, self.bids), normalized):
            for price, volume in levels:
                if volume == 0:
                    book.pop(price, None)
                else:
                    book[price] = volume
        if len(self.asks) + len(self.bids) > self.max_levels:
            self.reset()
            raise SequenceGap("Превышен лимит уровней; нужен новый снимок")
        self.sequence = i
        return True

    def totals(self, depth: int = 10) -> tuple[float, float]:
        return (sum(self.bids[p] for p in sorted(self.bids, reverse=True)[:depth]),
                sum(self.asks[p] for p in sorted(self.asks)[:depth]))

