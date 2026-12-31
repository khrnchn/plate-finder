"""End-to-end check against the fake site. Run: python tests/test_app.py"""

import asyncio
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path

os.environ.update(JPJ_BASE="http://127.0.0.1:8901/public", HEADLESS="1", PAUSE="0")
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]

import uvicorn  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

import app  # noqa: E402
import fake_jpj  # noqa: E402
from plate_finder import finder as finder_module  # noqa: E402

WANT = {"VSF 1234", "VSF 5678", "DFU 1234", "JL 5678 J", "QMX 5678", "MALAYSIA 1234"}
finder, fake = app.finder, fake_jpj.state


def serve(asgi, port):
    server = uvicorn.Server(uvicorn.Config(asgi, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()


async def until(check, seconds=40):
    end = time.time() + seconds
    while not check():
        assert time.time() < end, f"timed out: {finder.state} {finder.note} {finder.search}"
        await asyncio.sleep(0.05)


async def main():
    finder_module.read_env = lambda: {"JPJ_ID": "test-id", "JPJ_PASSWORD": "test-pass"}
    calls = {"n": 0}

    def read_captcha(_data):
        calls["n"] += 1
        return "WRONG" if calls["n"] == 1 else fake_jpj.state["captcha"]

    finder_module.captcha.solve = read_captcha
    serve(fake_jpj.app, 8901)
    serve(app.app, 8902)
    await asyncio.sleep(1)

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        ui = await browser.new_page(viewport={"width": 1100, "height": 900})
        errors = []
        ui.on("pageerror", lambda e: errors.append(str(e)))
        await ui.goto("http://127.0.0.1:8902/")
        assert await ui.locator("#go").is_disabled()

        async def look_for(*numbers):
            while await ui.locator("#chips .plate button").count():
                await ui.locator("#chips .plate button").first.click()
            await ui.fill("#digits", ", ".join(numbers))
            await ui.wait_for_function("!document.querySelector('#go').disabled")
            before = finder.search
            await ui.press("#digits", "Enter")
            await until(lambda: finder.search is not before)
            assert finder.search["numbers"] == list(numbers)

        async def log_in():
            await until(lambda: finder.state == "ready")

        await log_in()
        assert fake["captcha_seq"] == 1
        print("ok  auto-fills ID and password, reads the CAPTCHA, retries a wrong guess, then opens the form")
        await asyncio.sleep(6)
        assert fake["logged_in"], "the page's idle timer still reached the server"
        print("ok  the page's idle timer can't end the session")

        await ui.wait_for_function("!document.querySelector('#go').disabled")
        await look_for("1234", "5678")
        await until(lambda: finder.search["complete"])
        s = finder.search
        assert {r["plate"] for r in s["found"]} == WANT and not s["unknown"], s
        assert (s["checked"], s["unavailable"]) == (14, 7), s  # JL alone is closed, VSG is closed for both numbers
        assert next(r for r in s["found"] if r["prefix"] == "QMX")["areas"] == ["MUKAH", "SIBU"]
        print("ok  finds exactly the right plates, merges shared series")
        await ui.wait_for_function("document.querySelectorAll('#list li').length === 6")
        await ui.click("#sifted")
        await ui.fill("#filter", "johor")
        assert await ui.locator("#list li").count() == 1
        await ui.fill("#filter", "")
        await ui.keyboard.press("Escape")
        print("ok  the page shows and filters results")

        other = await browser.new_context()
        other_page = await other.new_page()
        await other_page.goto("http://127.0.0.1:8902/")
        other_sid = await other_page.evaluate("JSON.parse(localStorage.getItem('sid'))")
        mine_sid = await ui.evaluate("JSON.parse(localStorage.getItem('sid'))")
        status = await other_page.evaluate(
            "sid => fetch('/api/status', { headers: { 'X-Plate-Session': sid } }).then(r => r.json())", other_sid
        )
        assert status["search"]["numbers"] == [] and status["search"]["found"] == [], status
        mine = await ui.evaluate(
            "sid => fetch('/api/status', { headers: { 'X-Plate-Session': sid } }).then(r => r.json())", mine_sid
        )
        assert mine["search"]["numbers"] == ["1234", "5678"] and mine["search"]["found"], mine
        await other.close()
        print("ok  searches are isolated per browser")

        fake["stale_at"] = fake["posts"] + 20
        await look_for("5678")
        await until(lambda: not finder.search["running"])
        assert finder.search["complete"], finder.search
        assert {r["plate"] for r in finder.search["found"]} == {w for w in WANT if "5678" in w}
        print("ok  recovers when ids go stale mid-search")

        fake["broken"] = "KELANTAN"
        await look_for("1234")
        await until(lambda: not finder.search["running"])
        s = finder.search
        assert not s["complete"] and [a["name"] for a in s["areas"] if a["state"] == "retry"] == ["KELANTAN"], s
        assert s["unknown"] == [{"area": "KELANTAN", "plate": "DFU 1234", "why": "Ralat sistem"}], s
        await ui.get_by_text("1 area requires retry").wait_for()
        fake["broken"], before = "", fake["posts"]
        await ui.get_by_role("button", name="Retry").click()
        await until(lambda: finder.search["complete"])
        assert {r["plate"] for r in s["found"]} == {w for w in WANT if "1234" in w} and not s["unknown"], s
        assert fake["posts"] - before < 25, "retry went over finished areas again"
        print("ok  an unclear answer is never called unavailable, and Retry only redoes that area")

        finder_module.PAUSE = 0.3
        await look_for("1234", "5678")
        await until(lambda: finder.search["areas_done"] == 2)
        await ui.click("#stop")
        await until(lambda: not finder.search["running"])
        s = finder.search
        assert not s["complete"] and s["areas"][-1]["state"] == "pending" and not s["unknown"], s
        finder_module.PAUSE = 0
        await ui.get_by_role("button", name="Resume").click()
        await until(lambda: finder.search["complete"])
        assert {r["plate"] for r in s["found"]} == WANT and (s["checked"], s["unavailable"]) == (14, 7), s
        print("ok  Stop keeps the answers and Resume finishes the rest, counting nothing twice")

        await ui.click("#picked")
        await ui.get_by_label("All Sarawak").check()
        await ui.fill("#prefix", "q")
        await look_for("5678")
        await until(lambda: finder.search["complete"])
        s = finder.search
        assert (s["only"], s["prefixes"], s["checked"]) == (["MUKAH", "SIBU"], ["Q"], 2), s
        await ui.click("#reset")
        print("ok  area and prefix filters limit what is searched")

        fake["expire_at"] = fake["posts"] + 45
        await look_for("1234", "5678")
        await until(lambda: finder.resume_on_login and not finder.search["running"])
        assert not finder.search["complete"] and finder.search["found"] and "logged you out" in finder.search["error"]
        partial = finder.search["checked"]
        await log_in()
        await until(lambda: finder.search["complete"])
        assert {r["plate"] for r in finder.search["found"]} == WANT
        assert len(finder.search["found"]) == len(WANT)
        print(f"ok  a logout is reported as incomplete, and logging in again finishes it ({partial} answers kept)")

        r = await ui.request.get("http://127.0.0.1:8902/plates?digits=1234&area=kelantan", timeout=60000)
        assert [x["plate"] for x in (await r.json())["found"]] == ["DFU 1234"]
        for bad in ("", "12345", "abc", "0"):
            assert (await ui.request.get(f"http://127.0.0.1:8902/plates?digits={bad}")).status == 422
        r = await ui.request.get("http://127.0.0.1:8902/plates?digits=1", headers={"sec-fetch-site": "cross-site"})
        assert r.status == 403
        r = await ui.request.get("http://127.0.0.1:8902/", headers={"sec-fetch-site": "cross-site"})
        assert r.status == 200
        r = await ui.request.post(
            "http://127.0.0.1:8902/api/search",
            headers={"sec-fetch-site": "cross-site"},
            data={"digits": "1234", "areas": [], "prefixes": []},
        )
        assert r.status == 403
        print("ok  GET /plates works, rejects bad input and other websites")

        finder_module.SEARCH_LIMIT_PER_IP = 1
        finder.search_starts_by_ip["127.0.0.1"] = deque([time.monotonic()])
        r = await ui.request.post(
            "http://127.0.0.1:8902/api/search",
            data={"digits": "1234", "areas": [], "prefixes": []},
        )
        assert r.status == 429
        finder_module.SEARCH_LIMIT_PER_IP = 10
        finder.search_starts_by_ip.pop("127.0.0.1", None)
        print("ok  search rate limit rejects bursts")

        finder_module.PAUSE = 0.3
        await look_for("1234", "5678")
        await until(lambda: finder.search["running"])
        other = await browser.new_context()
        other_page = await other.new_page()
        await other_page.goto("http://127.0.0.1:8902/")
        other_sid = await other_page.evaluate("JSON.parse(localStorage.getItem('sid'))")
        r = await other_page.evaluate(
            """async sid => {
                const r = await fetch('/api/search', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-Plate-Session': sid },
                    body: JSON.stringify({ digits: '1234', areas: ['KELANTAN'], prefixes: [] }),
                });
                return [r.status, await r.json()];
            }""",
            other_sid,
        )
        assert r[0] == 200 and r[1]["search"]["queued"], r
        assert finder.search_owner == mine_sid and finder.search["running"]
        await other_page.get_by_text("Waiting for another search to finish", exact=True).wait_for()
        await ui.click("#stop")
        await until(lambda: finder.search_owner == other_sid and finder.search["running"])
        await until(lambda: finder.search["complete"])
        assert [x["plate"] for x in finder.search["found"]] == ["DFU 1234"], finder.search
        await other.close()
        finder_module.PAUSE = 0
        print("ok  a second search waits its turn and starts automatically")
        await look_for("1234", "5678")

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
