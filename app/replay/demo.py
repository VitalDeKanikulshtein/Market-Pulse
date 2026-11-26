"""Explicitly synthetic, seeded demonstration. No network, no fabricated exchange provenance."""
import random
from decimal import Decimal

from app.models import Instrument, Trade

INSTRUMENTS = {
    "SBER@TQBR": Instrument("SBER@TQBR", "Сбербанк", 2, Decimal("0.01")),
    "GAZP@TQBR": Instrument("GAZP@TQBR", "Газпром", 2, Decimal("0.01")),
    "VTBR@TQBR": Instrument("VTBR@TQBR", "ВТБ", 3, Decimal("0.001")),
    **{f"{ticker}@TQBR": Instrument(f"{ticker}@TQBR", name, 2, Decimal("0.01"))
       for ticker, name in [("LKOH", "Лукойл"), ("GMKN", "Норникель"), ("ROSN", "Роснефть"),
                            ("NVTK", "Новатэк"), ("TATN", "Татнефть"), ("MGNT", "Магнит"),
                            ("MOEX", "Московская биржа"), ("CHMF", "Северсталь"), ("ALRS", "Алроса"),
                            ("SNGS", "Сургутнефтегаз"), ("MTSS", "МТС"), ("AFLT", "Аэрофлот"),
                            ("SBERP", "Сбербанк-п")]},
}
BASE_PRICES = dict(zip(INSTRUMENTS, [27400, 12900, 84000, 680000, 11500, 48000, 102000, 61000,
                                   470000, 19500, 130000, 5200, 2500, 21000, 5800, 26000]))
START_MS = 1794985200000  # 18.11.2026 10:00 Moscow, synthetic scenario clock
DURATION = 1800
WARMUP = 1200
CHAPTERS = [(1260, "Объём"), (1410, "Частота"), (1590, "Импульс")]


def generate_demo(security_id: str = "SBER@TQBR", seed: int = 34) -> list[Trade]:
    rng = random.Random(seed + list(INSTRUMENTS).index(security_id) * 101)
    instrument = INSTRUMENTS[security_id]
    base = BASE_PRICES[security_id]
    raw_price = base
    result = []
    for second in range(DURATION):
        frequency_burst = 1410 <= second < 1425
        volume_burst = 1260 <= second < 1272
        momentum_burst = 1590 <= second < 1608
        count = rng.randint(32, 44) if frequency_burst else rng.randint(3, 7)
        times = sorted(rng.sample(range(1000), count))
        raw_price += 6 if momentum_burst else rng.choice([-1, 0, 0, 0, 1])
        for millisecond in times:
            volume = rng.randint(1, 2) if frequency_burst else rng.randint(3, 10)
            if volume_burst:
                volume *= 15
            result.append(Trade(security_id, START_MS + second * 1000 + millisecond,
                                Decimal(raw_price).scaleb(-instrument.decimals), volume, rng.randint(0, 1)))
    return result

