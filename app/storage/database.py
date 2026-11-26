"""SQLite WAL archive. Connections are short-lived and safe to use from worker threads."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from app.models import Anomaly, Trade


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS sessions(
              id TEXT PRIMARY KEY, security_id TEXT NOT NULL, source TEXT NOT NULL,
              created TEXT DEFAULT CURRENT_TIMESTAMP, config TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS trades(
              session_id TEXT NOT NULL, seq INTEGER NOT NULL, ts_ms INTEGER NOT NULL,
              payload TEXT NOT NULL, PRIMARY KEY(session_id, seq));
            CREATE INDEX IF NOT EXISTS ix_trades_time ON trades(session_id,ts_ms);
            CREATE TABLE IF NOT EXISTS anomalies(
              session_id TEXT NOT NULL, id TEXT NOT NULL, payload TEXT NOT NULL,
              PRIMARY KEY(session_id,id));
            CREATE TABLE IF NOT EXISTS book_messages(
              session_id TEXT NOT NULL, seq INTEGER NOT NULL, ts_ms INTEGER NOT NULL,
              snapshot INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(session_id,seq));
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def create_session(self, security_id: str, source: str, config: dict) -> str:
        session_id = uuid4().hex
        with self.connect() as db:
            db.execute("INSERT INTO sessions(id,security_id,source,config) VALUES(?,?,?,?)",
                       (session_id, security_id, source, json.dumps(config)))
        return session_id

    def append(self, session_id: str, trades: list[Trade], events: list[Anomaly]) -> None:
        with self.connect() as db:
            start = db.execute("SELECT COALESCE(MAX(seq),-1)+1 FROM trades WHERE session_id=?",
                               (session_id,)).fetchone()[0]
            db.executemany("INSERT INTO trades VALUES(?,?,?,?)",
                           [(session_id, start + i, t.ts_ms, json.dumps(t.to_dict()))
                            for i, t in enumerate(trades)])
            db.executemany("INSERT OR IGNORE INTO anomalies VALUES(?,?,?)",
                           [(session_id, e.id, json.dumps(e.to_dict(), ensure_ascii=False)) for e in events])

    def append_book(self, session_id: str, ts_ms: int, snapshot: bool, payload: dict,
                    events: list[Anomaly]) -> None:
        with self.connect() as db:
            seq = db.execute("SELECT COALESCE(MAX(seq),-1)+1 FROM book_messages WHERE session_id=?",
                             (session_id,)).fetchone()[0]
            db.execute("INSERT INTO book_messages VALUES(?,?,?,?,?)",
                       (session_id, seq, ts_ms, int(snapshot), json.dumps(payload)))
            db.executemany("INSERT OR IGNORE INTO anomalies VALUES(?,?,?)",
                           [(session_id, e.id, json.dumps(e.to_dict(), ensure_ascii=False)) for e in events])

    def sessions(self) -> list[dict]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("""
                SELECT s.*,COUNT(t.seq) AS count,MIN(t.ts_ms) AS start_ms,MAX(t.ts_ms) AS end_ms
                FROM sessions s LEFT JOIN trades t ON t.session_id=s.id
                GROUP BY s.id ORDER BY s.created DESC,s.rowid DESC LIMIT 100""")]

    def read(self, session_id: str) -> list[Trade]:
        with self.connect() as db:
            return [Trade.from_dict(json.loads(r[0])) for r in db.execute(
                "SELECT payload FROM trades WHERE session_id=? ORDER BY ts_ms,seq", (session_id,))]

    def read_events(self, session_id: str) -> list[dict]:
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute(
                "SELECT payload FROM anomalies WHERE session_id=? ORDER BY rowid", (session_id,))]

    def read_books(self, session_id: str) -> list[dict]:
        with self.connect() as db:
            return [{**dict(r), "payload": json.loads(r["payload"])} for r in db.execute(
                "SELECT ts_ms,snapshot,payload FROM book_messages WHERE session_id=? ORDER BY seq", (session_id,))]

    def clear_history(self, keep_sessions: tuple[str, ...] = ()) -> int:
        """Delete archive records atomically, retaining explicitly active sessions."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clause = " WHERE session_id NOT IN (" + ",".join("?" for _ in keep_sessions) + ")" if keep_sessions else ""
            for table in ("book_messages", "anomalies", "trades"):
                db.execute(f"DELETE FROM {table}" + clause, keep_sessions)
            clause = " WHERE id NOT IN (" + ",".join("?" for _ in keep_sessions) + ")" if keep_sessions else ""
            return db.execute("DELETE FROM sessions" + clause, keep_sessions).rowcount

