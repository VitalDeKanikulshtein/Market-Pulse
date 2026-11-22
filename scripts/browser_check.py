"""Browser acceptance test against a running app. Blocks all external requests (offline DEMO)."""
import asyncio
import json
import os
from pathlib import Path

from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


async def main():
    async with async_playwright() as p:
        channel = os.getenv("MP_BROWSER_CHANNEL", "msedge")
        browser = await p.chromium.launch(channel=None if channel == "chromium" else channel, headless=True)
        context = await browser.new_context(viewport={"width": 1440, "height": 1100})
        await context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(
            ("http://127.0.0.1:8080/", "ws://127.0.0.1:8080/", "data:")) else route.abort())
        page = await context.new_page()
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("console", lambda message: errors.append(message.text) if message.type == "error" else None)
        await page.goto("http://127.0.0.1:8080")
        await expect(page.locator(".chart canvas").first).to_be_visible()
        await page.locator(".replay button").nth(1).click()
        await expect(page.get_by_role("button", name="Запустить демо", exact=True)).to_be_enabled()
        await page.wait_for_timeout(800)

        async def chart_eval(expression):
            return await page.evaluate("""expr => {
              const id=document.querySelector('.chart').id.slice(1);
              const chart=getElement(id).chart;
              return new Function('chart','return ('+expr+')')(chart);
            }""", expression)

        points = await chart_eval("chart.getOption().series[0].data.length")
        assert points >= 1000, points
        await page.get_by_role("button", name="Запустить демо", exact=True).click()
        await expect(page.locator(".event").first).to_be_visible(timeout=15000)
        await page.get_by_role("button", name="Пауза", exact=True).click()
        await page.locator(".event").first.click()
        await expect(page.locator(".q-dialog .event-explanation")).to_be_visible()
        await expect(page.get_by_text("Robust Z", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await expect(page.locator(".q-dialog .event-explanation")).to_be_hidden()
        await page.wait_for_timeout(300)

        # Click an actual scatter marker using ECharts' coordinate transform.
        pixel = await chart_eval("(() => {const s=chart.getOption().series.find(s=>s.type==='scatter'&&s.data.length);"
                                 "return chart.convertToPixel({seriesId:s.id},s.data[0].value)})()")
        box = await page.locator(".chart").bounding_box()
        await page.mouse.click(box["x"] + pixel[0], box["y"] + pixel[1])
        await expect(page.locator(".q-dialog .event-explanation")).to_be_visible()
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await expect(page.locator(".q-dialog .event-explanation")).to_be_hidden()

        await page.locator(".filter-row .q-select").first.click()
        await page.get_by_role("option", name="Ценовой импульс", exact=True).click()
        await expect(page.locator(".event")).to_have_count(0)
        await page.wait_for_timeout(350)
        await page.locator(".filter-row .q-select").first.click()
        await page.get_by_role("option", name="Все типы", exact=True).click()
        await expect(page.locator(".event").first).to_be_visible()

        slider = page.locator(".q-slider").first
        track = await slider.bounding_box()
        await page.mouse.click(track["x"] + track["width"] * 0.4, track["y"] + track["height"] / 2)
        await expect(page.locator(".event")).to_have_count(0, timeout=10000)

        await page.get_by_role("button", name="Настройки", exact=True).click()
        await page.get_by_text("30 секунд", exact=True).click()
        await page.get_by_role("option", name="60 секунд", exact=True).click()
        await page.get_by_role("button", name="Применить", exact=True).click()
        await expect(page.locator(".detectors")).to_contain_text("Прогрев", timeout=10000)

        await page.locator(".topbar").get_by_role("button", name="Войти", exact=True).click()
        await expect(page.get_by_text("Вход в Cassandra", exact=True)).to_be_visible()
        await expect(page.get_by_label("Тикер / название", exact=True)).to_be_hidden()
        await page.get_by_role("button", name="Отмена", exact=True).click()
        await page.get_by_role("button", name="LIVE", exact=True).click()
        await expect(page.get_by_text("Для LIVE требуется авторизация", exact=True)).to_be_visible()
        await expect(page.get_by_label("Email Cassandra", exact=True)).to_be_hidden()
        await page.get_by_role("button", name="Перейти ко входу", exact=True).click()
        await expect(page.get_by_label("Email Cassandra", exact=True)).to_be_visible()
        await expect(page.get_by_label("Пароль", exact=True)).to_be_visible()
        await page.locator(".q-dialog").get_by_role("button", name="Войти", exact=True).click()
        await expect(page.get_by_text("Введите email и пароль", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Отмена", exact=True).click()

        await page.get_by_role("button", name="История", exact=True).click()
        await expect(page.get_by_text("Записанные сессии", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Открыть", exact=True).first.click()
        await expect(page.locator(".topbar")).to_contain_text("REPLAY")
        await page.locator(".replay button").nth(1).click()
        await expect(page.locator(".topbar")).to_contain_text("DEMO")

        media = ROOT / "test-results/screenshots"
        media.mkdir(parents=True, exist_ok=True)
        if not os.getenv("MP_SKIP_SCREENSHOTS"):
            await page.screenshot(path=str(media / "dashboard.png"), full_page=True)
        await page.set_viewport_size({"width": 390, "height": 844})
        await page.wait_for_timeout(500)
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "Mobile horizontal overflow"
        if not os.getenv("MP_SKIP_SCREENSHOTS"):
            await page.screenshot(path=str(media / "mobile.png"), full_page=True)
        assert not errors, errors
        print(json.dumps({"ok": True, "offline": True, "initial_chart_points": points,
                          "checks": ["demo", "feed", "marker-click", "filters", "seek", "settings",
                                     "missing-live-credentials", "history", "mobile"], "console_errors": errors}, indent=2))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

