"""Optional book analytics sampled at most once per event-time second."""
import hashlib
from collections import deque

from app.models import Anomaly

from .statistics import evidence


class ImbalanceDetector:
    def __init__(self, security_id: str, sensitivity: str = "balanced"):
        self.security_id = security_id
        self.sensitivity = sensitivity
        self.history: deque[float] = deque(maxlen=300)
        self.liquidity: deque[float] = deque(maxlen=300)
        self.last_second = -1
        self.last_event = {"imbalance": -10**12, "liquidity": -10**12}

    def update(self, ts_ms: int, bid: float, ask: float, price: float) -> list[Anomaly]:
        second = ts_ms // 1000
        if second <= self.last_second or bid + ask <= 0:
            return []
        self.last_second = second
        imbalance = (bid - ask) / (bid + ask)
        total = bid + ask
        events = []
        if len(self.history) >= 30:
            # Two-sided unusual imbalance, compared with the prior median.
            from statistics import median
            center = median(self.history)
            differences = [abs(v - center) for v in self.history]
            proof = evidence(abs(imbalance - center), differences, logarithmic=False)
            typical_total = median(self.liquidity)
            liquidity_changes = [abs(v - typical_total) for v in self.liquidity]
            liquidity_proof = evidence(abs(total - typical_total), liquidity_changes)
            threshold = {"quiet": 7, "balanced": 5.5, "sensitive": 3.5}[self.sensitivity]
            for kind, ev, val in (("imbalance", proof, abs(imbalance - center)),
                                  ("liquidity", liquidity_proof, abs(total - typical_total))):
                if ev.z >= threshold and val > ev.percentile and second - self.last_event[kind] >= 60:
                    text = (f"10 уровней: bid {bid:,.0f}, ask {ask:,.0f} лот.; "
                            f"дисбаланс {imbalance:+.1%}, медиана {center:+.1%}. "
                            f"Суммарная ликвидность {total:,.0f} против медианы {typical_total:,.0f}. "
                            "Изменение книги не доказывает манипуляцию.")
                    uid = hashlib.sha256(f"{self.security_id}:{ts_ms}:{kind}".encode()).hexdigest()[:20]
                    events.append(Anomaly(uid, self.security_id, ts_ms, kind, ev.score, 1, price, text,
                                          {"bid": bid, "ask": ask, "imbalance": imbalance,
                                           "typical_imbalance": center, "total": total,
                                           "typical_total": typical_total, "robust_z": ev.z,
                                           "observations": len(self.history)}))
                    self.last_event[kind] = second
        self.history.append(imbalance)
        self.liquidity.append(total)
        return events

