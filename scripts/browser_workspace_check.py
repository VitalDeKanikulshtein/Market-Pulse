"""Isolated offline browser acceptance: real pointer gestures, charts and multi-symbol analysis."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "test-results/workspace-check"


async def check(url):
    async with async_playwright() as p:
        channel = os.getenv("MP_BROWSER_CHANNEL", "msedge")
        browser = await p.chromium.launch(channel=None if channel == "chromium" else channel, headless=True)
        context = await browser.new_context(viewport={"width": 1600, "height": 1000})
        await context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(
            (url + "/", url.replace("http:", "ws:") + "/", "data:")) else route.abort())
        page = await context.new_page()
        page.set_default_timeout(15000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        await page.goto(url)
        await page.wait_for_function("window.MarketWorkspace?.ready === true", timeout=30000)
        await expect(page.locator(".chart")).to_have_count(2, timeout=30000)
        await page.wait_for_function("""() => [...document.querySelectorAll('.chart')].every(e =>
          getElement(e.id.slice(1)).chart?.getOption().series[0].data.length >= 1000)""")
        points = await page.evaluate("getElement(document.querySelector('.chart').id.slice(1)).chart.getOption().series[0].data.length")
        print("Initial charts ready", flush=True)

        assert await page.evaluate("document.documentElement.dataset.theme==='dark'")
        await page.get_by_role('button',name='Настройки',exact=True).click()
        await page.get_by_role('button',name='Светлая',exact=True).click()
        await page.wait_for_function("document.documentElement.dataset.theme==='light'")
        await page.get_by_role('button',name='Компактная',exact=True).click()
        await page.wait_for_function("document.documentElement.dataset.density==='compact'")
        await page.get_by_role('button',name='Океан',exact=True).click()
        await page.wait_for_function("document.documentElement.dataset.preset==='ocean'")
        await page.get_by_text('Пользовательская палитра',exact=True).click()
        await page.get_by_label('Основа',exact=True).click()
        await page.get_by_role('option',name='Светлая основа',exact=True).click()
        for label,value in [('Фон','#f7f0e5'),('Панели','#fffaf0'),('Текст','#28323e'),('Акцент','#3450aa')]:
            await page.get_by_label(label,exact=True).fill(value)
        await page.get_by_role('button',name='Применить свою палитру',exact=True).click()
        await page.wait_for_function("document.documentElement.dataset.preset==='custom'&&document.documentElement.dataset.theme==='light'")
        await page.locator('.settings-nav').get_by_role('button',name='События',exact=True).click()
        await page.get_by_label('Аномальный объём',exact=True).fill('#ff4d6d')
        await page.get_by_role('button',name='Сохранить цвета',exact=True).click()
        await page.wait_for_function("JSON.parse(localStorage.getItem('marketpulse.appearance.v1')).event_colors.volume==='#ff4d6d'")
        await page.screenshot(path=str(WORK/'settings-light.png'))
        await page.get_by_role('button',name='Закрыть настройки',exact=True).click()
        await expect(page.get_by_text('Настройки радара',exact=True)).to_be_hidden()
        await page.screenshot(path=str(WORK/'light.png'))
        await page.reload()
        await page.wait_for_function('MarketWorkspace.ready===true',timeout=30000)
        assert await page.evaluate("document.documentElement.dataset.theme==='light'&&document.documentElement.dataset.preset==='custom'&&document.documentElement.dataset.density==='compact'")
        assert await page.evaluate("getElement(document.querySelector('.chart').id.slice(1)).chart.getOption().series[0].showSymbol===false")
        await page.get_by_role('button',name='Настройки',exact=True).click()
        await page.get_by_role('button',name='Тёмная',exact=True).click()
        await page.get_by_role('button',name='Обычная',exact=True).click()
        await page.get_by_role('button',name='Закрыть настройки',exact=True).click()
        await expect(page.get_by_text('Настройки радара',exact=True)).to_be_hidden()

        await page.locator('.lm_tab:has(.lm_title:text-is("Обзор рынка")) .lm_close_tab').click()
        await expect(page.locator('.dock-panel[data-panel-type="watchlist"]')).to_have_count(0)
        await page.get_by_role('button',name='Окно',exact=True).click()
        await page.get_by_text('Обзор рынка',exact=True).click()
        await expect(page.locator('.dock-panel[data-panel-type="watchlist"]')).to_have_count(1)
        await expect(page.locator('.watch-row')).to_have_count(2)
        widget = page.locator('.dock-panel[data-panel-type="chart"]').first
        before = await widget.bounding_box()
        canvas_before = await widget.locator("canvas").first.bounding_box()
        splitter = page.locator('.lm_splitter.lm_horizontal').last
        box = await splitter.bounding_box()
        feed = page.locator('.dock-panel[data-panel-type="feed"]')
        feed_before = await feed.bounding_box()
        x,y=box['x']+3,box['y']+80
        await page.mouse.move(x,y);await page.mouse.down()
        await page.mouse.move(x-70,y,steps=10)
        await page.wait_for_timeout(150)
        during=await widget.bounding_box()
        canvas_during=await widget.locator('canvas').first.bounding_box()
        assert during['width'] < before['width'] - 40, (before,during)
        assert canvas_during['width'] < canvas_before['width'] - 40
        await page.mouse.move(x-140,y,steps=10)
        await page.wait_for_timeout(150)
        during_second=await widget.bounding_box()
        assert during_second['width'] < during['width'] - 40
        await page.mouse.up()
        await page.wait_for_timeout(400)
        after=await widget.bounding_box();feed_after=await feed.bounding_box()
        canvas_after=await widget.locator('canvas').first.bounding_box()
        assert after['width'] < before['width'] and feed_after['width'] > feed_before['width']
        assert abs((after['width']+feed_after['width'])-(before['width']+feed_before['width'])) < 3
        assert canvas_after['width'] < canvas_before['width']
        vertical=await page.locator('.lm_splitter.lm_vertical').first.bounding_box()
        await page.mouse.move(vertical['x']+80,vertical['y']+3);await page.mouse.down()
        await page.mouse.move(vertical['x']+80,vertical['y']+63,steps=15);await page.mouse.up()
        await page.get_by_role("button", name="Закрепить", exact=True).click()
        await page.wait_for_function("MarketWorkspace.root.classList.contains('is-locked')")
        locked_box=await widget.bounding_box()
        box=await splitter.bounding_box()
        await page.mouse.move(box['x']+3,box['y']+80);await page.mouse.down()
        await page.mouse.move(box['x']-70,box['y']+80,steps=10);await page.mouse.up()
        assert await widget.bounding_box()==locked_box
        await page.get_by_role("button", name="Закреплено", exact=True).click()
        # Whole watchlist tile, including price, selects the instrument.
        await page.locator('.watch-row').filter(has_text='GAZP').locator('.watch-numbers').click()
        await expect(page.locator('.focus-summary')).to_contain_text('GAZP')
        # Native docking shows a preview; neighbours remain stationary until drop.
        source=await page.locator('.lm_tab').filter(has_text='SBER').first.bounding_box()
        target=page.locator('.dock-panel[data-panel-type="chart"]').nth(1)
        target_before=await target.bounding_box()
        await page.mouse.move(source['x']+20,source['y']+12);await page.mouse.down()
        await page.mouse.move(source['x']+35,source['y']+40,steps=8)
        await page.wait_for_timeout(200)
        target_before=await target.bounding_box()
        await page.mouse.move(target_before['x']+12,target_before['y']+target_before['height']/2,steps=25)
        await expect(page.locator('.lm_dropTargetIndicator')).to_be_visible()
        assert await target.bounding_box()==target_before
        await page.mouse.up();await page.wait_for_timeout(300)
        assert await page.evaluate("""() => {const r=MarketWorkspace.root.getBoundingClientRect();return [...document.querySelectorAll('.dock-panel')].filter(e=>e.style.display!=='none').every(e=>{const b=e.getBoundingClientRect();return b.left>=r.left-1&&b.right<=r.right+1&&b.top>=r.top-1&&b.bottom<=r.bottom+1})}""")
        old_count=await page.locator('.dock-panel').count()
        await page.locator('.lm_tab:has(.lm_title:text-is("GAZP"))').locator('.lm_close_tab').click()
        await expect(page.locator('.dock-panel')).to_have_count(old_count-1)
        await page.get_by_role("button", name="Окно", exact=True).click()
        await page.get_by_text("График", exact=True).click()
        await expect(page.locator('.dock-panel')).to_have_count(old_count)
        print("Shared edges, docking preview, tile selection and close/add passed",flush=True)

        await page.wait_for_function("!document.querySelector('.preset-select').classList.contains('q-field--disabled')")
        await page.locator(".preset-select").click()
        await page.get_by_role("option", name="4 графика", exact=True).click()
        await expect(page.locator(".chart")).to_have_count(4, timeout=60000)
        print("Four charts ready", flush=True)
        await page.get_by_role("button", name="Сохранить раскладку", exact=True).click()
        await page.get_by_label("Название", exact=True).fill("Четыре окна")
        await page.get_by_role("button", name="Сохранить", exact=True).click()
        await expect(page.get_by_text("Сохранить раскладку", exact=True)).to_be_hidden()

        started = time.monotonic()
        await page.wait_for_function("!document.querySelector('.preset-select').classList.contains('q-field--disabled')")
        await page.locator(".preset-select").click()
        await page.get_by_role("option", name="10 инструментов", exact=True).click()
        await expect(page.locator(".chart")).to_have_count(10, timeout=90000)
        await expect(page.locator(".watch-row")).to_have_count(10)
        await page.wait_for_function("""() => [...document.querySelectorAll('.chart')].length === 10 &&
          [...document.querySelectorAll('.chart')].every(e => getElement(e.id.slice(1)).chart?.getOption().series[0].data.length >= 1000)""", timeout=30000)
        ten_seconds = round(time.monotonic() - started, 2)
        print("Ten charts ready", flush=True)
        # A unified feed receives independently calculated events from several instruments.
        await page.get_by_role("button", name="Объём", exact=True).click()
        await expect(page.locator(".event").first).to_be_visible(timeout=20000)
        await page.get_by_role("button", name="Пауза", exact=True).click()
        assert await page.locator('.event').first.evaluate("e=>getComputedStyle(e).borderLeftWidth==='4px'")
        await page.locator(".event").first.click()
        await expect(page.locator(".event-explanation")).to_be_visible(timeout=15000)
        await expect(page.get_by_text("Robust Z", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await expect(page.locator(".event-explanation")).to_be_hidden()
        chart_locator = page.locator(".chart").first
        await chart_locator.scroll_into_view_if_needed()
        pixel = await chart_locator.evaluate("""e => {const c=getElement(e.id.slice(1)).chart;
          const s=c.getOption().series.find(s=>s.type==='scatter'&&s.data.length);
          return c.convertToPixel({seriesId:s.id},s.data[0].value)}""")
        chart_box = await chart_locator.bounding_box()
        await page.mouse.click(chart_box["x"] + pixel[0], chart_box["y"] + pixel[1])
        await expect(page.locator(".event-explanation")).to_be_visible(timeout=10000)
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await expect(page.locator(".event-explanation")).to_be_hidden()
        await page.locator(".type-filter").click()
        await page.get_by_role("option", name="Ценовой импульс", exact=True).click()
        await expect(page.locator(".event")).to_have_count(0)
        await page.locator(".type-filter").click()
        await page.get_by_role("option", name="Все типы", exact=True).click()
        await expect(page.locator(".event").first).to_be_visible()

        saved_layout = await page.evaluate("MarketWorkspace.save()")
        await page.reload()
        await page.wait_for_function("window.MarketWorkspace?.ready === true", timeout=60000)
        await expect(page.locator(".chart")).to_have_count(10, timeout=60000)
        await page.wait_for_function("localStorage.getItem('marketpulse.panels.v2') !== null")
        restored = await page.evaluate("MarketWorkspace.save()")
        assert saved_layout["root"] == restored["root"], (saved_layout["root"], restored["root"])

        await page.get_by_role("button", name="Окно", exact=True).click()
        await page.get_by_text("Стакан", exact=True).click()
        await expect(page.locator(".book-content")).to_be_visible()
        await expect(page.locator(".book-content")).to_contain_text("Нет данных стакана")
        await page.locator(".watch-row").filter(has_text="MGNT").locator(".watch-remove").click()
        await expect(page.locator(".watch-row")).to_have_count(9, timeout=20000)
        await expect(page.locator(".chart")).to_have_count(9)
        await page.get_by_role("button", name="Инструмент", exact=True).click()
        await page.get_by_label("Добавить в обзор", exact=True).click()
        await page.get_by_role("option", name="ALRS · Алроса", exact=True).click()
        await page.keyboard.press("Escape")
        await page.get_by_role("button", name="Применить", exact=True).click()
        await expect(page.locator(".watch-row")).to_have_count(10, timeout=30000)
        await expect(page.locator(".chart")).to_have_count(10, timeout=30000)

        # Auth remains separate from mode switching.
        await page.get_by_role("button", name="LIVE", exact=True).click()
        await expect(page.get_by_text("Для LIVE требуется авторизация", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Перейти ко входу", exact=True).click()
        await expect(page.get_by_label("Email Cassandra", exact=True)).to_be_visible()
        await expect(page.get_by_text("Для LIVE требуется авторизация", exact=True)).to_be_hidden()
        await page.get_by_role("button", name="Отмена", exact=True).click()
        await expect(page.get_by_text("Вход в Cassandra", exact=True)).to_be_hidden()
        # Restore the saved custom preset, then arrange ten charts for the final screenshot.
        await page.wait_for_function("!document.querySelector('.preset-select').classList.contains('q-field--disabled')")
        await page.locator(".preset-select").click()
        await page.get_by_role("option", name="Четыре окна", exact=True).click()
        await expect(page.locator(".chart")).to_have_count(4, timeout=30000)
        await page.wait_for_function("!document.querySelector('.preset-select').classList.contains('q-field--disabled')")
        await page.locator(".preset-select").click()
        await page.get_by_role("option", name="10 инструментов", exact=True).click()
        await expect(page.locator(".chart")).to_have_count(10, timeout=30000)
        await page.wait_for_function("""() => [...document.querySelectorAll('.chart')].every(e =>
          getElement(e.id.slice(1)).chart?.getOption().series[0].data.length >= 1000)""")
        await page.screenshot(path=str(WORK / "desktop.png"))
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.wait_for_timeout(700)
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "mobile overflow"
        assert await page.evaluate("MarketWorkspace.mobile === true")
        await page.screenshot(path=str(WORK / "mobile.png"))
        await page.set_viewport_size({"width": 1600, "height": 1000})
        await page.get_by_role("button", name="История", exact=True).click()
        await expect(page.get_by_text("Записанные сессии", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Открыть", exact=True).first.click()
        await expect(page.locator(".topbar")).to_contain_text("REPLAY", timeout=15000)
        await expect(page.locator(".watch-row")).to_have_count(1)
        await page.get_by_role("button", name="Настройки", exact=True).click()
        await page.get_by_role("button", name="Аналитика", exact=True).click()
        await page.get_by_text("30 секунд", exact=True).click()
        await page.get_by_role("option", name="60 секунд", exact=True).click()
        await page.get_by_role("button", name="Применить", exact=True).click()
        await expect(page.get_by_text("Настройки радара", exact=True)).to_be_hidden()
        await expect(page.locator(".statusbar")).to_contain_text("Окно 60 с")
        before_sessions=await (await page.request.get(url+'/api/sessions')).json()
        assert len(before_sessions)>1
        await page.get_by_role('button',name='Настройки',exact=True).click()
        await page.locator('.settings-nav').get_by_role('button',name='История',exact=True).click()
        await page.get_by_role('button',name='Очистить архив',exact=True).click()
        await expect(page.get_by_text('Очистить архив?',exact=True)).to_be_visible()
        await page.get_by_role('button',name='Отмена',exact=True).click()
        assert len(await (await page.request.get(url+'/api/sessions')).json())==len(before_sessions)
        await page.get_by_role('button',name='Очистить архив',exact=True).click()
        await page.get_by_role('button',name='Подтвердить удаление',exact=True).click()
        await expect(page.get_by_text('Настройки радара',exact=True)).to_be_hidden()
        assert len(await (await page.request.get(url+'/api/sessions')).json())==1
        await expect(page.locator('.topbar')).to_contain_text('REPLAY')
        await page.get_by_role('button',name='Настройки',exact=True).click()
        await page.get_by_role('button',name='Сбросить всю историю',exact=True).click()
        await page.get_by_role('button',name='Подтвердить удаление',exact=True).click()
        await expect(page.get_by_text('Настройки радара',exact=True)).to_be_hidden()
        assert await (await page.request.get(url+'/api/sessions')).json()==[]
        await expect(page.locator('.event')).to_have_count(0)
        await page.get_by_role('button',name='История',exact=True).click()
        await expect(page.get_by_text('История пуста',exact=True)).to_be_visible()
        await page.get_by_role('button',name='Закрыть',exact=True).click()
        await page.get_by_role('button',name='Запустить демо',exact=True).click()
        await expect(page.get_by_role('button',name='Пауза',exact=True)).to_be_visible(timeout=20000)
        await page.get_by_role('button',name='Пауза',exact=True).click()
        await page.get_by_role('button',name='Инструмент',exact=True).click()
        await page.get_by_label('Добавить в обзор',exact=True).click()
        await page.get_by_role('option',name='GAZP · Газпром',exact=True).click()
        await page.keyboard.press('Escape')
        await page.get_by_role('button',name='Применить',exact=True).click()
        await expect(page.locator('.watch-row')).to_have_count(2,timeout=30000)
        await page.locator('.watch-row').filter(has_text='SBER').locator('.watch-remove').click()
        await expect(page.locator('.watch-row')).to_have_count(1)
        await expect(page.locator('.watch-row')).to_contain_text('GAZP')
        await page.get_by_role('button',name='Убрать все инструменты',exact=True).click()
        await expect(page.locator('.watch-row')).to_have_count(0)
        await expect(page.locator('.chart')).to_have_count(0)
        await page.reload()
        await page.wait_for_function('MarketWorkspace.ready===true',timeout=30000)
        await expect(page.locator('.watch-row')).to_have_count(0)
        await page.get_by_role('button',name='Инструмент',exact=True).click()
        await page.get_by_label('Добавить в обзор',exact=True).click()
        await page.get_by_role('option',name='GAZP · Газпром',exact=True).click()
        await page.keyboard.press('Escape')
        await page.get_by_role('button',name='Применить',exact=True).click()
        await expect(page.locator('.watch-row')).to_have_count(1,timeout=30000)
        await expect(page.locator('.chart')).to_have_count(1)
        assert not errors, errors
        print(json.dumps({"ok": True, "offline": True, "initial_points": points,
                          "ten_chart_setup_seconds": ten_seconds, "console_errors": errors,
                          "checks": ["continuous-splitters-before-mouseup", "canvas-resize", "docking-preview", "whole-tile-selection", "bounds", "layout-lock", "close-add",
                                     "four-charts", "custom-preset", "ten-streams", "unified-feed", "event-detail", "marker-click", "filters",
                                     "reload-layout", "book-panel", "remove-add-symbol", "live-auth-guard", "mobile",
                                     "history-replay", "analysis-settings", "light-dark", "appearance-reload", "no-price-point-cloud", "cancel-delete", "clear-archive", "full-reset", "restart-after-reset", "custom-palette", "event-colours", "watch-window", "remove-primary", "empty-watchlist-reload", "add-after-clear"]}, indent=2))
        await browser.close()


async def main():
    WORK.mkdir(parents=True, exist_ok=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "MP_PORT": str(port), "MP_DATABASE": str(WORK / f"acceptance-{port}.sqlite3"),
           "MP_ACCESS_TOKEN": "", "MP_REFRESH_TOKEN": "", "MP_EMAIL": "", "MP_PASSWORD": ""}
    with (WORK / "server.log").open("w", encoding="utf8") as log:
        process = subprocess.Popen([sys.executable, "-m", "app.main"], cwd=ROOT, env=env,
                                   stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            async with httpx.AsyncClient() as client:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("Acceptance server stopped; see test-results/workspace-check/server.log")
                    try:
                        if (await client.get(url + "/api/health")).status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    await asyncio.sleep(0.2)
                else:
                    raise RuntimeError("Acceptance server not ready")
            await check(url)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    asyncio.run(main())
