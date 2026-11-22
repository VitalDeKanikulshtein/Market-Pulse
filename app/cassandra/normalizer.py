"""Cassandra units/time boundary. Source assumptions are explicit and testable."""
import math
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from app.models import Instrument, Trade

MOSCOW = ZoneInfo("Europe/Moscow")


def normalize_time(value: object, mode: str = "moscow_encoded_utc") -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Ожидалась числовая метка миллисекунд")
    if not 946684800000 <= value <= 4102444800000:
        raise ValueError("Метка вне поддерживаемого диапазона 2000–2100")
    encoded = datetime.fromtimestamp(value / 1000, timezone.utc)
    if mode == "moscow_encoded_utc":
        # Preserve wall clock digits; interpret them as Moscow, then derive the real UTC instant.
        return int(encoded.replace(tzinfo=None).replace(tzinfo=MOSCOW).timestamp() * 1000)
    if mode == "utc":
        return int(value)
    raise ValueError("Неизвестный режим времени")


def normalize_trade(raw: object, instrument: Instrument, time_mode: str) -> Trade | None:
    if not isinstance(raw, dict):
        return None
    try:
        p, v, side = raw["p"], raw["v"], raw["type"]
        if isinstance(p, bool) or isinstance(v, bool) or isinstance(side, bool):
            return None
        price = Decimal(str(p))
        if not price.is_finite() or price != price.to_integral_value() or price <= 0:
            return None
        volume = float(v)
        if not math.isfinite(volume) or volume <= 0 or side not in (0, 1):
            return None
        return Trade(instrument.security_id, normalize_time(raw["t"], time_mode),
                     price.scaleb(-instrument.decimals), volume, int(side))
    except (KeyError, ValueError, TypeError, OverflowError, InvalidOperation):
        return None


def normalize_instrument(raw: dict, board: int) -> Instrument:
    security_id = str(raw["securityId"])
    decimals = int(raw["decimals"])
    if not security_id or not 0 <= decimals <= 12:
        raise ValueError("Некорректная точность инструмента")
    step = Decimal(str(raw["priceStep"]))
    if not step.is_finite() or step <= 0:
        raise ValueError("Некорректный шаг цены")
    return Instrument(security_id, str(raw.get("fullName") or raw.get("shortName") or security_id),
                      decimals, step, board)

