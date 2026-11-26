"""Isolated UI regression. Fake Cassandra credentials/data; production port is untouched."""
import argparse
import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "test-results/session-check"
WORK.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(ROOT))


def serve(port):
    from nicegui import app, ui
    from app.config import Settings
    from app.service import PulseService
    from app.cassandra.auth import TokenManager
    from app.cassandra.client import MarketClient
    from app.ui.dashboard import register_pages

    settings = Settings(_env_file=None, database=WORK / f"session-check-{port}.sqlite",
                        access_token="", refresh_token="", email="", password="",
                        api_url="https://mock.invalid", auth_url="https://mock.invalid")
    service = PulseService(settings)
    asyncio.run(service._http.aclose())
    calls = []

    def handler(request):
        if request.url.path.endswith("login"):
            calls.append("login")
            claim = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 1800}).encode()).decode()
            return httpx.Response(200, json={"accessToken": "x." + claim.rstrip("=") + ".x",
                                             "refreshToken": "regression-fake-refresh"})
        if request.url.path.startswith("/Security/"):
            def instrument(symbol, name, decimals=2):
                return {"securityId": symbol, "decimals": decimals, "priceStep": str(10 ** -decimals), "fullName": name}
            if request.url.path.startswith('/Security/1'):
                rows=[instrument('10021','Фьючерс SiZ6',4)]
            elif '/find/' in request.url.path:
                query=request.url.path.split('/')[-1].casefold()
                rows=[i for i in [instrument('SBER@TQBR','Test SBER'),instrument('GAZP@TQBR','Газпром')] if query in (i['securityId']+i['fullName']).casefold()]
            else:
                rows=[instrument('SBER@TQBR','Test SBER'),instrument('GAZP@TQBR','Газпром')]
            return httpx.Response(200, json={"data":rows})
        raise AssertionError("Unexpected mock path")

    service._http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    service.auth = TokenManager(settings, service._http)
    service.market = MarketClient(settings.api_url, service.auth, service._http)

    async def fake_live(instrument):
        # No network transport. One unfinished trade exercises sparse LIVE rendering.
        from decimal import Decimal
        from app.analytics import AnalyticsEngine
        from app.models import Trade
        await service.clear_additional()
        await service._stop()
        service.instrument = instrument
        service.engine = AnalyticsEngine(instrument.security_id, service.config)
        service.engine.ingest(Trade(instrument.security_id, int(time.time() * 1000), Decimal("43.04"), 17, 0))
        service.mode, service.synthetic, service.state = "LIVE", False, "waiting"
        service.version += 1
    async def fake_child_stream(worker):
        instrument = worker.instrument
        from decimal import Decimal
        from app.models import Trade
        worker.engine.ingest(Trade(instrument.security_id, int(time.time() * 1000), Decimal("43.04"), 17, 0))
        worker.state = "streaming"
        worker.version += 1
        await asyncio.Event().wait()
    PulseService._live_loop = fake_child_stream
    service.live = fake_live
    app.on_startup(service.startup)
    app.on_shutdown(service.shutdown)

    @app.get("/__test_status")
    async def test_status():
        return {"login_calls": len(calls), "session": service.auth.has_session, "mode": service.mode}

    register_pages(service)
    ui.run(host="127.0.0.1", port=port, show=False, reload=False, dark=True)


async def check(port):
    from playwright.async_api import async_playwright, expect
    url = f"http://127.0.0.1:{port}"
    process = subprocess.Popen([sys.executable, str(Path(__file__)), "--serve", "--port", str(port)],
                               cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        async with httpx.AsyncClient() as client:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Regression server stopped")
                try:
                    if (await client.get(url + "/__test_status")).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError("Regression server not ready")
            async with async_playwright() as p:
                channel = os.getenv("MP_BROWSER_CHANNEL", "msedge")
                browser = await p.chromium.launch(channel=None if channel == "chromium" else channel, headless=True)
                page = await browser.new_page(viewport={"width": 1440, "height": 1000})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(url)
                await page.wait_for_function("window.MarketWorkspace?.ready === true", timeout=30000)
                header = page.locator(".topbar")
                await header.get_by_role("button", name="Войти", exact=True).click()
                await page.get_by_label("Email Cassandra", exact=True).fill("test@example.invalid")
                await page.get_by_label("Пароль", exact=True).fill("test-only-password")
                await page.locator(".q-dialog").get_by_role("button", name="Войти", exact=True).click()
                await expect(header.get_by_role("button", name="Аккаунт", exact=True)).to_be_visible()
                await page.get_by_role("button", name="LIVE", exact=True).click()
                await expect(page.locator('.catalog-table tbody tr')).to_have_count(2)
                await page.locator('.catalog-table tbody tr').first.get_by_role('button',name='Избранное',exact=True).click()
                await page.locator('.catalog-tabs').get_by_role('button',name='Избранное',exact=True).click()
                await expect(page.locator('.catalog-table tbody tr')).to_have_count(1)
                await page.locator('.catalog-table tbody tr').first.click()
                await expect(page.locator('.catalog-selection')).to_contain_text('Выбрано: 1')
                await page.locator('.catalog-tabs').get_by_role('button',name='Все',exact=True).click()
                await page.get_by_label('Поиск инструментов',exact=True).fill('GAZP')
                await expect(page.locator('.catalog-table tbody tr')).to_have_count(1)
                await expect(page.locator('.catalog-table tbody tr').first).to_contain_text('GAZP')
                await page.locator('.catalog-table tbody tr').first.click()
                await expect(page.locator('.catalog-selection')).to_contain_text('Выбрано: 2')
                await page.get_by_label('Поиск инструментов',exact=True).fill('')
                await page.get_by_role('button',name='Фьючерсы MOEX',exact=True).click()
                await expect(page.locator('.catalog-table tbody tr').first).to_contain_text('10021')
                await expect(page.locator('.catalog-selection')).to_contain_text('SBER')
                await page.get_by_role('button',name='Акции MOEX',exact=True).click()
                await expect(page.locator('.catalog-table tbody tr')).to_have_count(2)
                await page.screenshot(path=str(WORK/'catalog.png'))
                await page.get_by_role("button", name="Подключить LIVE", exact=True).click()
                await expect(page.locator('.replay')).to_be_hidden()
                await expect(page.locator('.watch-row')).to_have_count(2, timeout=20000)
                await expect(page.locator('.chart')).to_have_count(2)
                await expect(page.locator('[data-panel-type=chart] .panel-title')).to_contain_text(['SBER','GAZP'])
                await page.wait_for_function("""() => {const el=document.querySelector('.chart');const c=el&&getElement(el.id.slice(1)).chart;
                  if(!c)return false;const s=c.getOption().series;return s[0].showSymbol&&s[0].data.length===1&&s[1].data[0][1]===17;}""")
                for _ in range(2):
                    await page.reload()
                    await expect(header.get_by_role("button", name="Аккаунт", exact=True)).to_be_visible()
                    await expect(header.get_by_role("button", name="Войти", exact=True)).to_have_count(0)
                    await expect(header.get_by_role("button", name="LIVE", exact=True)).to_have_attribute(
                        "aria-pressed", "true")
                await header.get_by_role("button", name="Аккаунт", exact=True).click()
                await expect(page.get_by_text("Вход выполнен", exact=True)).to_be_visible()
                await expect(page.get_by_label("Пароль", exact=True)).to_be_hidden()
                status = (await client.get(url + "/__test_status")).json()
                assert status == {"login_calls": 1, "session": True, "mode": "LIVE"}, status
                await page.screenshot(path=str(WORK/'account-logout.png'))
                await page.get_by_role('button',name='Выйти',exact=True).click()
                await expect(header.get_by_role('button',name='Войти',exact=True)).to_be_visible(timeout=20000)
                await expect(page.locator('.replay')).to_be_visible()
                signed_out=(await client.get(url+'/__test_status')).json()
                assert signed_out=={'login_calls':1,'session':False,'mode':'DEMO'},signed_out
                await page.reload()
                await page.wait_for_function('MarketWorkspace.ready===true',timeout=30000)
                await expect(header.get_by_role('button',name='Войти',exact=True)).to_be_visible()
                await page.get_by_role('button',name='LIVE',exact=True).click()
                await expect(page.get_by_text('Для LIVE требуется авторизация',exact=True)).to_be_visible()
                await page.get_by_role('button',name='Отмена',exact=True).click()
                assert not errors, errors
                await browser.close()
                print(json.dumps({"ok": True, "reloads": 2, "login_calls": 1,
                                  "account_restored": True, "live_mode_retained": True,
                                  "backend": "mock", "single_unfinished_tick_visible": True, "live_hides_replay": True, "logout_survives_reload": True, "catalog": ["browse-without-typing", "search", "boards", "favorites", "multi-selection"], "production_connection_untouched": True}))
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


parser = argparse.ArgumentParser()
parser.add_argument("--serve", action="store_true")
parser.add_argument("--port", type=int)
args = parser.parse_args()
if args.serve:
    serve(args.port)
else:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    asyncio.run(check(port))
