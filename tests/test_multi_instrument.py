import asyncio
from decimal import Decimal

import pytest

from app.config import Settings
from app.models import Instrument
from app.service import PulseService


async def test_independent_engines_recordings_and_removed_workers_are_closed(tmp_path):
    service = PulseService(Settings(_env_file=None, database=tmp_path / "multi.sqlite3"))
    try:
        await service.demo("SBER@TQBR")
        await service.set_additional_instruments(["GAZP@TQBR", "VTBR@TQBR"])
        workers = service.tracked_services()
        assert len(workers) == 3
        assert len({w.session_id for w in workers.values()}) == 3
        assert all(w.engine.security_id == symbol for symbol, w in workers.items())
        assert all(w.auth is service.auth and w.market is service.market for w in workers.values())
        assert all(w.current_ms == service.current_ms for w in workers.values())
        removed = workers["GAZP@TQBR"]
        service.set_speed(30)
        service.toggle_play()
        assert all(w.playing and w.speed == 30 for w in workers.values())
        await service.seek(0.8)
        assert all(not w.playing for w in workers.values())
        assert max(w.current_ms for w in workers.values()) - min(w.current_ms for w in workers.values()) < 1000
        assert all(w.engine.events for w in workers.values())
        await service.set_additional_instruments(["VTBR@TQBR"])
        assert removed._task is None and removed._http.is_closed
        assert set(service.tracked_services()) == {"SBER@TQBR", "VTBR@TQBR"}
    finally:
        await service.shutdown()


async def test_live_requires_actual_security_metadata_and_source_switch_stops_children(tmp_path, monkeypatch):
    service = PulseService(Settings(_env_file=None, database=tmp_path / "live.sqlite3"))
    async def idle(_):
        await asyncio.Event().wait()
    monkeypatch.setattr(PulseService, "_live_loop", idle)
    try:
        primary = Instrument("1001", "Фьючерс", 4, Decimal("0.0025"), 1)
        secondary = Instrument("1002", "Другой фьючерс", 5, Decimal("0.00005"), 1)
        await service.live(primary)
        with pytest.raises(ValueError, match="справочника"):
            await service.set_additional_instruments(["GAZP@TQBR"])
        await service.set_additional_instruments([secondary])
        child = service.additional_services["1002"]
        assert child.instrument == secondary and child.mode == "LIVE"
        assert child.auth is service.auth
        await service.demo("SBER@TQBR")
        assert not service.additional_services
        assert child._task is None and child._http.is_closed
    finally:
        await service.shutdown()


async def test_demo_supports_sixteen_symbols_and_limit_is_validated_before_mutation(tmp_path):
    from app.replay.demo import INSTRUMENTS, generate_demo
    assert len(INSTRUMENTS) >= 16
    for symbol in INSTRUMENTS:
        trades = generate_demo(symbol)
        assert trades and all(t.price > 0 and t.security_id == symbol for t in trades)
    service = PulseService(Settings(_env_file=None, database=tmp_path / "limit.sqlite3"))
    try:
        service.mode = "LIVE"
        instruments = [Instrument(str(i), "Test", 2, Decimal("0.01")) for i in range(16)]
        with pytest.raises(ValueError, match="16"):
            await service.set_additional_instruments(instruments)
        assert service.additional_services == {}
    finally:
        await service.shutdown()
