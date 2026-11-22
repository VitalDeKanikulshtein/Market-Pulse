from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any, Literal

Kind = Literal["volume", "frequency", "momentum", "imbalance", "liquidity"]
TITLES = {
    "volume": "Аномальный объём", "frequency": "Ускорение сделок",
    "momentum": "Ценовой импульс", "imbalance": "Дисбаланс стакана",
    "liquidity": "Изменение ликвидности",
}


@dataclass(frozen=True, slots=True)
class Instrument:
    security_id: str
    name: str
    decimals: int
    price_step: Decimal
    board: int = 0


@dataclass(frozen=True, slots=True)
class Trade:
    security_id: str
    ts_ms: int  # actual UTC epoch milliseconds, after explicit source normalization
    price: Decimal
    volume: float  # lots, never currency turnover
    side: int

    def to_dict(self) -> dict:
        return {**asdict(self), "price": str(self.price)}

    @classmethod
    def from_dict(cls, value: dict) -> "Trade":
        return cls(**{**value, "price": Decimal(value["price"])})


@dataclass(slots=True)
class Bar:
    second: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0
    count: int = 0

    def add(self, trade: Trade) -> None:
        price = float(trade.price)
        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price
        self.volume += trade.volume
        self.count += 1


@dataclass(frozen=True, slots=True)
class Anomaly:
    id: str
    security_id: str
    ts_ms: int
    kind: Kind
    score: float
    window: int
    price: float
    explanation: str
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

