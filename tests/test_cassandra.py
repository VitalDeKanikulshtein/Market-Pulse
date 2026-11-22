from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.cassandra.normalizer import normalize_instrument, normalize_time, normalize_trade
from app.cassandra.orderbook import OrderBook, SequenceGap
from app.cassandra.signalr import FrameParser
from app.models import Instrument


@pytest.mark.parametrize("decimals,raw,expected", [(0, 102500, "102500"), (2, 27435, "274.35"),
                                                  (3, 12345, "12.345"), (4, 125678, "12.5678")])
def test_decimal_conversion(decimals, raw, expected):
    instrument = Instrument("6631370", "Фьючерс", decimals, Decimal("1"), 1)
    trade = normalize_trade({"p": raw, "v": 2, "type": 0, "t": 1794988800000}, instrument, "utc")
    assert trade.price == Decimal(expected)
    assert trade.security_id == "6631370"


def test_time_is_moscow_wallclock_encoded_as_utc():
    encoded = 1794992400000
    normalized = normalize_time(encoded)
    assert normalized == encoded - 10800000
    wall = datetime.fromtimestamp(encoded / 1000, ZoneInfo("UTC"))
    actual = datetime.fromtimestamp(normalized / 1000, ZoneInfo("Europe/Moscow"))
    assert (wall.hour, wall.minute) == (actual.hour, actual.minute)
    assert normalize_time(encoded, "utc") == encoded


@pytest.mark.parametrize("raw", [None, {}, [], {"p": "NaN", "v": 1, "type": 0, "t": 1794988800000},
                                  {"p": 1, "v": -1, "type": 0, "t": 1794988800000},
                                  {"p": 1, "v": 1, "type": 0, "t": None},
                                  {"p": 1.5, "v": 1, "type": 0, "t": 1794988800000}])
def test_bad_trade_is_ignored(raw):
    assert normalize_trade(raw, Instrument("X", "X", 2, Decimal("0.01")), "utc") is None


def test_security_numeric_id_and_metadata():
    instrument = normalize_instrument({"securityId": "6631370", "decimals": 0, "priceStep": 10}, 1)
    assert instrument.security_id == "6631370" and instrument.price_step == 10


def frame(i, asks=None, bids=None):
    return {"s": "X", "i": i, "a": [] if asks is None else asks, "b": [] if bids is None else bids}


def level(price, volume):
    return {"p": price, "l": {"v": volume}}


def test_snapshot_delta_zero_removal_and_reset():
    book = OrderBook("X")
    assert book.apply(frame(100, [level(101, 5), level(102, 7)], [level(99, 10)]))
    assert book.apply(frame(105, [level(101, 0)], [level(98, 15)]))
    assert book.asks == {102: 7} and book.bids == {99: 10, 98: 15}
    assert not book.apply(frame(104, [level(102, 0)]))
    book.reset()
    assert book.apply(frame(1))
    assert not book.asks and not book.bids


@pytest.mark.parametrize("raw", [None, {"s": "X", "a": None, "b": [], "i": 1},
                                  {"s": "Y", "a": [], "b": [], "i": 1},
                                  frame(1, [level(1, -1)]), frame(1, [level(1, float("nan"))])])
def test_malformed_book_never_mutates(raw):
    book = OrderBook("X")
    assert not book.apply(raw)
    assert book.sequence is None


def test_delta_validation_is_atomic_and_strict_gap_invalidates():
    book = OrderBook("X", strict_sequence=True)
    book.apply(frame(1, [level(100, 2)]))
    assert not book.apply(frame(2, [level(100, 3), {"p": 102}]))
    assert book.asks == {100: 2}
    with pytest.raises(SequenceGap):
        book.apply(frame(3))
    assert book.sequence is None and not book.asks


def test_signalr_fragments_multiple_records_and_corruption():
    parser = FrameParser()
    assert parser.feed('{"type":') == []
    assert parser.feed('6}\x1eBAD\x1e{}\x1e') == [{"type": 6}, {}]
    assert parser.malformed == 1
    assert parser.feed(b'[]\x1e\xff') == []

