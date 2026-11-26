import asyncio
from decimal import Decimal

from app.config import Settings
from app.models import Instrument
from app.service import PulseService
from app.ui.charts import chart_options
from app.ui.palettes import CUSTOM_DEFAULT, PRESETS, color, events, palette


async def test_remove_first_live_symbol_preserves_other_subscription_and_account(tmp_path, monkeypatch):
    async def idle(_):
        await asyncio.Event().wait()
    monkeypatch.setattr(PulseService, "_live_loop", idle)
    service = PulseService(Settings(_env_file=None, database=tmp_path / "watch.sqlite", access_token="fake-access"))
    try:
        first = Instrument("BANE@TQBR", "First", 1, Decimal("0.5"))
        second = Instrument("GAZP@TQBR", "Second", 2, Decimal("0.01"))
        await service.live(first)
        await service.set_additional_instruments([second])
        child = service.additional_services[second.security_id]
        task = child._task
        await service.remove_instrument(first.security_id)
        assert set(service.tracked_services()) == {second.security_id}
        assert child._task is task and not task.done()
        assert service._task is None
        assert service.snapshot()["instrument"] == second.security_id
        await service.clear_instruments()
        assert service.tracked_services() == {}
        assert child._task is None and child._http.is_closed
        assert service.auth.has_session and len(service.db.sessions()) == 2
        await service.set_additional_instruments([second])
        assert set(service.tracked_services()) == {second.security_id}
        assert service.instrument == second and service._primary_visible
    finally:
        await service.shutdown()


async def test_demo_can_remove_primary_keep_clock_and_restore_empty_watchlist(tmp_path):
    service = PulseService(Settings(_env_file=None, database=tmp_path / "demo-watch.sqlite"))
    try:
        await service.demo("SBER@TQBR")
        await service.set_additional_instruments(["GAZP@TQBR"])
        child = service.additional_services["GAZP@TQBR"]
        await service.remove_instrument("SBER@TQBR")
        before = child.current_ms
        service.toggle_play()
        await asyncio.sleep(.25)
        assert child.current_ms > before and child.playing
        assert service.engine.accepted == 0  # the removed symbol is no longer analysed
        await service.restore_demo_instruments([])
        assert not service.tracked_services() and service._task is None
        await service.restore_demo_instruments(["GAZP@TQBR"])
        assert set(service.tracked_services()) == {"GAZP@TQBR"}
    finally:
        await service.shutdown()


def test_custom_palettes_validate_values_and_apply_event_colours():
    assert len(PRESETS) >= 7
    assert len({palette(key)["background"] for key in PRESETS}) == len(PRESETS)
    assert color("#AABBCC", "#000000") == "#aabbcc"
    assert color("red; background:url(secret)", "#000000") == "#000000"
    chosen = palette("custom", {**CUSTOM_DEFAULT, "accent": "#f04d85"})
    overrides = events("dark", {"volume": "#ff4d6d"})
    options = chart_options([], [], "dark", chosen, overrides)
    assert options["series"][0]["lineStyle"]["color"] == "#f04d85"
    assert options["series"][2]["itemStyle"]["color"] == "#ff4d6d"
