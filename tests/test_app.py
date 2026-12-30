"""End-to-end check against the fake site. Run: python tests/test_app.py"""

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

os.environ.update(JPJ_BASE="http://127.0.0.1:8901/public", HEADLESS="1", PAUSE="0")
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]

import uvicorn  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

import app as finder_app  # noqa: E402
import fake_jpj  # noqa: E402

WANT = {"VSF 1234", "VSF 5678", "DFU 1234", "JL 5678 J", "QMX 5678"}
finder, fake = finder_app.finder, fake_jpj.state


def serve(asgi, port):
    server = uvicorn.Server(uvicorn.Config(asgi, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()


async def until(check, seconds=40):
    end = time.time() + seconds
    while not check():
        assert time.time() < end, f"timed out: {finder.state} {finder.note} {finder.search}"
        await asyncio.sleep(0.05)


async def main():
    finder_app.read_env = lambda: {"JPJ_ID": "test-id", "JPJ_PASSWORD": "test-pass"}
    serve(fake_jpj.app, 8901)
    serve(finder_app.app, 8902)
    await asyncio.sleep(1)
    shots = os.environ.get("SHOTS")

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        ui = await browser.new_page(viewport={"width": 1100, "height": 900})
        errors = []
        ui.on("pageerror", lambda e: errors.append(str(e)))
        await ui.goto("http://127.0.0.1:8902/")
        assert await ui.locator("#go").is_disabled()

        async def log_in():
            fake["logged_in"] = False
            await ui.click("#login")
            await until(lambda: finder.state == "login" and finder.page and "login" in finder.page.url)
            loop = finder.page._impl_obj._loop
            await asyncio.sleep(1.5)
            filled = asyncio.run_coroutine_threadsafe(
                finder.page.eval_on_selector_all("input:not([type=radio])", "all => all.map(e => e.value)"), loop)
            assert await asyncio.wrap_future(filled) == ["test-id", "test-pass", ""], "prefill"
            asyncio.run_coroutine_threadsafe(finder.page.click("#in"), loop)  # stands in for the person
            await until(lambda: finder.state == "ready")

        await log_in()
        print("ok  fills ID and password, leaves the CAPTCHA to the person, then opens the form")
        await asyncio.sleep(6)
        assert fake["logged_in"], "the page's idle timer still reached the server"
        print("ok  the page's idle timer can't end the session")

        await ui.wait_for_function("!document.querySelector('#go').disabled")
        await ui.fill("#digits", "1234, 5678")
        await ui.click("#go")
        await until(lambda: finder.search["complete"])
        s = finder.search
        assert {r["plate"] for r in s["found"]} == WANT and not s["unknown"], s
        assert next(r for r in s["found"] if r["prefix"] == "QMX")["areas"] == ["MUKAH", "SIBU"]
        print("ok  finds exactly the right plates, merges shared series")
        await ui.wait_for_function("document.querySelectorAll('#list li').length === 5")
        if shots:
            await ui.screenshot(path=shots + "/wide.png", full_page=True)
            await ui.set_viewport_size({"width": 390, "height": 844})
            await ui.screenshot(path=shots + "/phone.png", full_page=True)
        await ui.fill("#filter", "johor")
        assert await ui.locator("#list li").count() == 1
        await ui.fill("#filter", "")
        print("ok  the page shows and filters results")

        fake["stale_at"] = fake["posts"] + 20
        await ui.fill("#digits", "5678")
        await ui.click("#go")
        await until(lambda: finder.search["numbers"] == ["5678"] and not finder.search["running"])
        assert finder.search["complete"], finder.search
        assert {r["plate"] for r in finder.search["found"]} == {w for w in WANT if "5678" in w}
        print("ok  recovers when ids go stale mid-search")

        fake["expire_at"] = fake["posts"] + 45
        await ui.fill("#digits", "1234 5678")
        await ui.click("#go")
        await until(lambda: finder.state == "expired" and not finder.search["running"])
        assert not finder.search["complete"] and finder.search["found"] and "logged you out" in finder.search["error"]
        partial = finder.search["checked"]
        await ui.wait_for_selector("#login:visible")
        await log_in()
        await ui.click("#resume")
        await until(lambda: finder.search["complete"])
        assert {r["plate"] for r in finder.search["found"]} == WANT
        assert len(finder.search["found"]) == len(WANT)
        print(f"ok  a logout is reported as incomplete, and Continue finishes it ({partial} answers kept)")

        r = await ui.request.get("http://127.0.0.1:8902/plates?digits=1234&area=kelantan", timeout=60000)
        assert [x["plate"] for x in (await r.json())["found"]] == ["DFU 1234"]
        for bad in ("", "12345", "abc", "0"):
            assert (await ui.request.get(f"http://127.0.0.1:8902/plates?digits={bad}")).status == 422
        r = await ui.request.get("http://127.0.0.1:8902/plates?digits=1", headers={"sec-fetch-site": "cross-site"})
        assert r.status == 403
        print("ok  GET /plates works, rejects bad input and other websites")

        form = finder.client.form
        book = next(u for u, label in form.buttons.items() if label == "Seterusnya")
        try:
            finder.client._click(book)
            raise AssertionError("booking button was allowed")
        except RuntimeError:
            pass
        assert fake["booked"] == 0 and not errors, errors
        print("ok  the booking button is never pressed")
        await browser.close()
    print("\nAll checks passed.")
    os._exit(0)


asyncio.run(main())
