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

        widget = page.locator(".grid-stack-item").first
        before = await widget.bounding_box()
        canvas_before = await widget.locator("canvas").first.bounding_box()
        handle = await widget.locator(".ui-resizable-se").bounding_box()
        x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
        await page.mouse.move(x, y)
        await page.mouse.down()
        await page.mouse.move(x - 180, y + 110, steps=20)
        await page.mouse.up()
        await page.wait_for_timeout(500)
        after = await widget.bounding_box()
        canvas_after = await widget.locator("canvas").first.bounding_box()
        assert after["width"] < before["width"] and after["height"] > before["height"], (before, after)
        assert canvas_after["width"] < canvas_before["width"] and canvas_after["height"] > canvas_before["height"]
        # Drag by its title, then try to resize beyond the right boundary.
        title = await widget.locator(".panel-title").bounding_box()
        await page.mouse.move(title["x"] + 20, title["y"] + 6)
        await page.mouse.down()
        await page.mouse.move(title["x"] + 235, title["y"] + 60, steps=20)
        await page.mouse.up()
        handle = await widget.locator(".ui-resizable-e").bounding_box()
        await page.mouse.move(handle["x"] + 4, handle["y"] + handle["height"] / 2)
        await page.mouse.down()
        await page.mouse.move(1750, handle["y"] + handle["height"] / 2, steps=20)
        await page.mouse.up()
        await page.wait_for_timeout(400)
        assert await page.evaluate("MarketWorkspace.grid.engine.nodes.every(n=>n.x>=0&&n.x+n.w<=MarketWorkspace.grid.getColumn())")
        await page.get_by_role("button", name="Раскладка", exact=True).click()
        await page.wait_for_function("MarketWorkspace.grid.opts.disableDrag && MarketWorkspace.grid.opts.disableResize")
        await page.get_by_role("button", name="Закреплено", exact=True).click()

        old_count = await page.locator(".grid-stack-item").count()
        await widget.locator(".window-close").click()
        await expect(page.locator(".grid-stack-item")).to_have_count(old_count - 1)
        await page.get_by_role("button", name="Окно", exact=True).click()
        await page.get_by_text("График", exact=True).click()
        await expect(page.locator(".grid-stack-item")).to_have_count(old_count)
        print("Resize, bounds, drag, close/add passed", flush=True)

        await page.locator(".preset-select").click()
        await page.get_by_role("option", name="4 графика", exact=True).click()
        await expect(page.locator(".chart")).to_have_count(4, timeout=60000)
        print("Four charts ready", flush=True)
        await page.get_by_role("button", name="Сохранить раскладку", exact=True).click()
        await page.get_by_label("Название", exact=True).fill("Четыре окна")
        await page.get_by_role("button", name="Сохранить", exact=True).click()
        await expect(page.get_by_text("Сохранить раскладку", exact=True)).to_be_hidden()

        started = time.monotonic()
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
        assert sorted(saved_layout, key=lambda n: n["id"]) == sorted(restored, key=lambda n: n["id"]), (saved_layout, restored)

        await page.get_by_role("button", name="Окно", exact=True).click()
        await page.get_by_text("Стакан", exact=True).click()
        await expect(page.locator(".book-content")).to_be_visible()
        await expect(page.locator(".book-content")).to_contain_text("Нет данных стакана")
        await page.locator(".watch-row").filter(has=page.get_by_role("button", name="MGNT", exact=True)).locator(".watch-remove").click()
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
        await page.locator(".preset-select").click()
        await page.get_by_role("option", name="Четыре окна", exact=True).click()
        await expect(page.locator(".chart")).to_have_count(4, timeout=30000)
        await page.locator(".preset-select").click()
        await page.get_by_role("option", name="10 инструментов", exact=True).click()
        await expect(page.locator(".chart")).to_have_count(10, timeout=30000)
        await page.wait_for_function("""() => [...document.querySelectorAll('.chart')].every(e =>
          getElement(e.id.slice(1)).chart?.getOption().series[0].data.length >= 1000)""")
        await page.screenshot(path=str(WORK / "desktop.png"))
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.wait_for_timeout(700)
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "mobile overflow"
        assert await page.evaluate("MarketWorkspace.grid.getColumn() === 1")
        await page.screenshot(path=str(WORK / "mobile.png"))
        await page.set_viewport_size({"width": 1600, "height": 1000})
        await page.get_by_role("button", name="История", exact=True).click()
        await expect(page.get_by_text("Записанные сессии", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Открыть", exact=True).first.click()
        await expect(page.locator(".topbar")).to_contain_text("REPLAY", timeout=15000)
        await expect(page.locator(".watch-row")).to_have_count(1)
        await page.get_by_role("button", name="Настройки", exact=True).click()
        await page.get_by_text("30 секунд", exact=True).click()
        await page.get_by_role("option", name="60 секунд", exact=True).click()
        await page.get_by_role("button", name="Применить", exact=True).click()
        await expect(page.get_by_text("Настройки радара", exact=True)).to_be_hidden()
        await expect(page.locator(".statusbar")).to_contain_text("Окно 60 с")
        assert not errors, errors
        print(json.dumps({"ok": True, "offline": True, "initial_points": points,
                          "ten_chart_setup_seconds": ten_seconds, "console_errors": errors,
                          "checks": ["pointer-resize", "canvas-resize", "drag", "bounds", "layout-lock", "close-add",
                                     "four-charts", "custom-preset", "ten-streams", "unified-feed", "event-detail", "marker-click", "filters",
                                     "reload-layout", "book-panel", "remove-add-symbol", "live-auth-guard", "mobile",
                                     "history-replay", "analysis-settings"]}, indent=2))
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
