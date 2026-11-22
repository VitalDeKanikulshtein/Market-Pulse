"""Record ~85 seconds of the running application. Requires Playwright's ffmpeg component."""
import asyncio
import os
import time
from pathlib import Path

from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


async def main():
    media = ROOT / "docs/media"
    media.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        channel = os.getenv("MP_BROWSER_CHANNEL", "msedge")
        browser = await p.chromium.launch(channel=None if channel == "chromium" else channel)
        context = await browser.new_context(viewport={"width": 1440, "height": 1100},
                                           record_video_dir=str(ROOT / "test-results/video"),
                                           record_video_size={"width": 1440, "height": 1100})
        page = await context.new_page()
        page.set_default_timeout(12000)
        await page.goto("http://127.0.0.1:8080")
        await page.get_by_role("button", name="Настройки", exact=True).click()
        await page.locator(".q-dialog .q-select").first.click()
        await page.get_by_role("option", name="30 секунд", exact=True).click()
        await page.get_by_role("button", name="Применить", exact=True).click()
        await page.locator(".replay button").nth(1).click()
        await expect(page.get_by_role("button", name="Запустить демо", exact=True)).to_be_enabled()
        start = time.monotonic()
        await page.wait_for_timeout(4000)
        await page.get_by_role("button", name="Запустить демо", exact=True).click()
        await expect(page.locator(".event").first).to_be_visible(timeout=15000)
        await page.wait_for_timeout(1500)
        await page.locator(".event").first.click()
        await page.wait_for_timeout(5000)
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await page.wait_for_timeout(5500)
        await page.locator(".event").first.click()
        await page.wait_for_timeout(5000)
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await page.wait_for_timeout(10000)
        await page.locator(".event").first.click()
        await page.wait_for_timeout(4500)
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await page.wait_for_timeout(800)
        await page.screenshot(path=str(media / "dashboard.png"), full_page=True)
        await page.locator(".main-grid").screenshot(path=str(media / "product.png"))
        await page.locator(".chart").screenshot(path=str(media / "chart.png"))
        await page.wait_for_timeout(7000)
        track = await page.locator(".q-slider").first.bounding_box()
        await page.mouse.click(track["x"] + track["width"] * 0.7, track["y"] + track["height"] / 2)
        await page.wait_for_timeout(5000)
        await page.get_by_role("button", name="История", exact=True).click()
        await page.wait_for_timeout(4000)
        await page.get_by_role("button", name="Закрыть", exact=True).click()
        await page.get_by_role("button", name="LIVE", exact=True).click()
        await page.get_by_role("button", name="Перейти ко входу", exact=True).click()
        await page.locator(".q-dialog").get_by_role("button", name="Войти", exact=True).click()
        await page.wait_for_timeout(5000)
        await page.get_by_role("button", name="Отмена", exact=True).click()
        remaining = 85 - (time.monotonic() - start)
        if remaining > 0:
            await page.wait_for_timeout(remaining * 1000)
        video = page.video
        await context.close()
        await video.save_as(str(media / "demo.webm"))
        print(f"Recorded {time.monotonic() - start:.1f} seconds; {media / 'demo.webm'}")
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())

