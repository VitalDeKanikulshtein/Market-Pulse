from decimal import Decimal

import httpx
import pytest
from pydantic import SecretStr

from app.cassandra.auth import TokenManager
from app.cassandra.client import CassandraError
from app.config import Settings
from app.models import Anomaly, Trade
from app.service import PulseService
from app.storage.database import Database
from app.ui.charts import chart_options


def test_clear_archive_keeps_active_trades_events_and_books(tmp_path):
    db = Database(tmp_path / "archive.sqlite")
    old = db.create_session("X", "LIVE", {})
    active = db.create_session("X", "LIVE", {})
    trade = Trade("X", 1000, Decimal("43.04"), 17, 0)
    event = Anomaly("event", "X", 1000, "volume", 70, 30, 43.04, "example", {})
    for session in (old, active):
        db.append(session, [trade], [event])
        db.append_book(session, 1000, True, {"i": 1}, [])
    assert db.clear_history((active,)) == 1
    assert [s["id"] for s in db.sessions()] == [active]
    assert db.read(old) == db.read_events(old) == db.read_books(old) == []
    assert db.read(active) == [trade]
    assert len(db.read_events(active)) == len(db.read_books(active)) == 1
    assert db.clear_history() == 1
    assert db.sessions() == db.read(active) == db.read_events(active) == db.read_books(active) == []


async def test_full_reset_stops_workers_and_leaves_archive_empty(tmp_path):
    service = PulseService(Settings(_env_file=None, database=tmp_path / "reset.sqlite"))
    try:
        await service.demo("SBER@TQBR")
        await service.set_additional_instruments(["GAZP@TQBR"])
        child = service.additional_services["GAZP@TQBR"]
        service.toggle_play()
        await service.reset_history()
        assert service.db.sessions() == []
        assert service.mode == "DEMO" and not service.playing and service._task is None
        assert not service.dataset and not service.engine.events and not service.engine.chart_bars()
        assert child._http.is_closed and child._task is None
        assert not service.additional_services
        # Explicitly starting a new scenario after reset remains possible.
        await service.demo("SBER@TQBR")
        assert service.session_id and service.dataset
    finally:
        await service.shutdown()


async def test_logout_blocks_environment_auto_login_and_removes_token_pair():
    def reject_request(_):
        raise AssertionError("Signing out must prevent automatic reauthentication")
    settings = Settings(_env_file=None, access_token=SecretStr("old-access"), refresh_token=SecretStr("old-refresh"),
                        email=SecretStr("env@example.invalid"), password=SecretStr("env-password"))
    async with httpx.AsyncClient(transport=httpx.MockTransport(reject_request)) as client:
        auth = TokenManager(settings, client)
        await auth.logout()
        assert not auth.has_session and not auth.has_credentials
        assert not auth._access and not auth._refresh
        with pytest.raises(CassandraError, match="повторно"):
            await auth.token()


def test_regular_price_line_has_no_point_cloud_and_themes_keep_events():
    from app.models import Bar
    bars = [Bar(i, 43, 43.1, 42.9, 43 + i / 100, 17, 1) for i in range(5)]
    event = Anomaly("event", "X", 3000, "volume", 70, 30, 43.03, "example", {})
    dark = chart_options(bars, [event])
    light = chart_options(bars, [event], theme="light")
    assert not dark["series"][0]["showSymbol"] and dark["series"][0]["connectNulls"]
    assert dark["series"][0]["data"] == light["series"][0]["data"]
    assert dark["series"][0]["lineStyle"]["color"] != light["series"][0]["lineStyle"]["color"]
    assert dark["series"][2]["data"] == light["series"][2]["data"]
