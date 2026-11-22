from dataclasses import asdict

from app.analytics import AnalyticsEngine
from app.config import Settings
from app.replay.demo import generate_demo
from app.service import PulseService
from app.storage.database import Database


def test_sqlite_restart_preserves_decimal_and_results(tmp_path):
    db_path = tmp_path / "session.sqlite"
    db = Database(db_path)
    trades = generate_demo("VTBR@TQBR")
    engine = AnalyticsEngine(trades[0].security_id)
    expected = [e for t in trades for e in engine.ingest(t)]
    session = db.create_session(trades[0].security_id, "DEMO", {})
    db.append(session, trades[:3000], [])
    db.append(session, trades[3000:], expected)
    reopened = Database(db_path)
    restored = reopened.read(session)
    assert restored == trades
    replay = AnalyticsEngine(trades[0].security_id)
    actual = [e for t in restored for e in replay.ingest(t)]
    assert actual == expected
    assert len(reopened.read_events(session)) == len(expected)
    assert reopened.sessions()[0]["count"] == len(trades)


async def test_seek_rebuilds_causal_history_and_settings(tmp_path):
    service = PulseService(Settings(_env_file=None, database=tmp_path / "pulse.sqlite"))
    try:
        await service.startup()
        await service.seek(0.95)
        expected = [asdict(e) for e in service.engine.events]
        await service.seek(0.3)
        assert not service.engine.events
        await service.seek(0.95)
        assert [asdict(e) for e in service.engine.events] == expected
        assert service.mode == "DEMO" and service.synthetic
        await service.configure(60, "quiet")
        assert service.config.windows == (60,)
        session = service.session_id
        await service.load_session(session)
        assert service.mode == "REPLAY" and service.synthetic
    finally:
        await service.shutdown()

