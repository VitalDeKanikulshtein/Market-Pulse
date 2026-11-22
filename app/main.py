import asyncio

from fastapi import HTTPException
from nicegui import app, ui

from app.config import Settings
from app.service import PulseService
from app.ui.dashboard import register_pages
from app.utils.logging import configure_logging

configure_logging()
settings = Settings()
service = PulseService(settings)
app.on_startup(service.startup)
app.on_shutdown(service.shutdown)


@app.get("/api/health")
async def health():
    return {"ok": True, "product": "Market Pulse", "live_verified": False}


@app.get("/api/status")
async def status():
    return service.snapshot()


@app.get("/api/events")
async def events():
    return [e.to_dict() for e in sorted(service.engine.events, key=lambda e: (e.ts_ms, e.id))]


@app.get("/api/sessions")
async def sessions():
    return await asyncio.to_thread(service.db.sessions)


@app.get("/api/sessions/{session_id}/events")
async def session_events(session_id: str):
    rows = await asyncio.to_thread(service.db.sessions)
    if not any(r["id"] == session_id for r in rows):
        raise HTTPException(404, "Сессия не найдена")
    return await asyncio.to_thread(service.db.read_events, session_id)


register_pages(service)

if __name__ in {"__main__", "__mp_main__"}:
    ui.run(host=settings.host, port=settings.port, title="Market Pulse · Cassandra", language="ru",
           dark=True, show=False, reload=False, prod_js=True, fastapi_docs=True,
           favicon="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 64 64%22>"
                   "<rect width=%2264%22 height=%2264%22 rx=%2216%22 fill=%22%23151c26%22/>"
                   "<path d=%22M8 36h12l7-19 10 32 7-20h12%22 fill=%22none%22 stroke=%22%23b6ef66%22 "
                   "stroke-width=%225%22/></svg>")

