"""Every state of the page, with made-up answers for all 32 areas. Run: python tests/test_ui.py
Set SHOTS to a folder to save screenshots."""

import json
import os
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

STATIC = Path(__file__).parent.parent / "static"
AREAS = """BEAUFORT,BETONG,BINTULU,JOHOR,KAPIT,KEDAH,KELANTAN,KENINGAU,KOTA KINABALU,KOTA SAMARAHAN,KUCHING,KUDAT,LAHAD DATU,
LAWAS,LIMBANG,MELAKA,MIRI,MUKAH,NEGERI SEMBILAN,PAHANG,PERAK,PERLIS,PULAU PINANG,SANDAKAN,SARIKEI,SELANGOR,SIBU,SRI AMAN,TAWAU,
TERENGGANU,WILAYAH PERSEKUTUAN KUALA LUMPUR,WILAYAH PERSEKUTUAN PUTRAJAYA""".replace("\n", "").split(",")
SHOTS = os.environ.get("SHOTS")


def plate(prefix, number, *areas, suffix=""):
    return {
        "plate": " ".join(p for p in (prefix, number, suffix) if p),
        "prefix": prefix,
        "number": number,
        "suffix": suffix,
        "areas": list(areas),
        "price": "300.00",
        "checked_at": time.time() - len(prefix) * 40,
    }


FOUND = [
    plate("SB", "88", "SANDAKAN", suffix="L"),
    plate("QMX", "1234", "MUKAH", "SIBU"),
    plate("JYK", "1234", "JOHOR"),
    plate("KGA", "88", "KEDAH"),
    plate("MALAYSIA", "1234", "SELANGOR"),
    plate("VSF", "88", AREAS[30]),
]


def snapshot(state="ready", done=0, retry=(), running=False, found=(), numbers=("88", "1234"), error="", **top):
    areas = [
        {
            "name": n,
            "state": "retry" if n in retry else "done" if i < done else "pending",
            "checked": 0,
            "series_done": int(i < done),
            "series_total": int(i < done),
        }
        for i, n in enumerate(AREAS)
    ]
    current = ""
    if running:
        areas[done].update(state="searching", series_done=3, series_total=11)
        current = AREAS[done]
    finished = sum(a["state"] == "done" for a in areas)
    search = {
        "numbers": list(numbers),
        "only": [],
        "prefixes": [],
        "running": running,
        "complete": finished == 32,
        "error": error,
        "elapsed": 84.2,
        "current": current,
        "areas_done": finished,
        "areas_total": 32 if numbers else 0,
        "areas": areas if numbers else [],
        "checked": 210,
        "unavailable": 204,
        "found": list(found),
        "unknown": [{"area": a, "plate": "ABC 88", "why": "Ralat sistem"} for a in retry],
    }
    return {"state": state, "note": "", "areas": AREAS, "resuming": False, "stopping": False, "search": search} | top


FAILED = ("KEDAH", "PERAK", "SIBU", "TAWAU", "MIRI")
retrying = snapshot(done=32, retry=FAILED[1:], found=FOUND)
retrying["search"].update(running=True, current="KEDAH")
retrying["search"]["areas"][5].update(state="searching")

STATES = {
    "offline": (snapshot("offline", numbers=()), ["Not connected", "Connect to mySIKAP to search."]),
    "offline-hosted": (
        snapshot("offline", numbers=(), auto_login=True, note="JPJ login failed."),
        ["Not connected", "Connect to mySIKAP to search.", "JPJ login failed. Press Connect to reconnect."],
    ),
    "login": (snapshot("login", numbers=()), ["Waiting for login", "Finish logging in."]),
    "idle": (
        snapshot(numbers=()),
        ["mySIKAP connected", "Which number do you want on your plate?", "Enter up to five numbers."],
    ),
    "searching-empty": (
        snapshot(done=5, running=True),
        ["Checking Kedah", "5 of 32 areas checked", "0 matches", "No matches found yet"],
    ),
    "searching": (
        snapshot(done=20, running=True, found=FOUND[:4]),
        ["Checking Perak", "20 of 32 areas checked", "4 matches", "1:24", "4 plates available"],
    ),
    "searching-retry": (
        snapshot(done=20, running=True, retry=("KEDAH", "MIRI"), found=FOUND[:4]),
        ["18 of 32 areas checked", "2 areas require retry"],
    ),
    "retrying": (retrying, ["Checking Kedah", "27 of 32 areas checked", "4 areas require retry"]),
    "complete": (snapshot(done=32, found=FOUND), ["Checked all 32 areas", "6 plates available", "RM300"]),
    "no-matches": (
        snapshot(done=32),
        ["No plates available for 88 or 1234", "mySIKAP isn't offering them in any area right now."],
    ),
    "stopped": (snapshot(done=12, found=FOUND[:2]), ["Stopped", "12 of 32 areas checked", "Resume"]),
    "partial": (
        snapshot(done=32, retry=FAILED, found=FOUND),
        ["Finished", "27 of 32 areas checked", "5 areas require retry", "Retry"],
    ),
    "partial-empty": (
        snapshot(done=32, retry=("KEDAH",)),
        ["No matches found yet", "1 area still hasn't given a full answer.", "1 area requires retry"],
    ),
    "expired": (
        snapshot(
            "login", done=12, found=FOUND[:2], error="JPJ logged you out before the search finished.", resuming=True
        ),
        ["Session expired", "Log in again in the mySIKAP window.", "12 of 32 areas checked"],
    ),
    "expired-hosted": (
        snapshot(
            "login",
            done=12,
            found=FOUND[:2],
            error="JPJ logged you out before the search finished.",
            resuming=True,
            auto_login=True,
        ),
        ["Reconnecting", "Reconnecting to mySIKAP.", "Your search continues where it stopped."],
    ),
    "expired-hosted-offline": (
        snapshot(
            "offline",
            done=12,
            found=FOUND[:2],
            error="JPJ logged you out before the search finished.",
            resuming=True,
            auto_login=True,
            note="JPJ login failed.",
        ),
        ["Session expired", "JPJ login failed. Press Connect to reconnect and continue the search."],
    ),
    "broke": (snapshot(done=12, error="The search stopped early: boom"), ["Search interrupted", "Resume"]),
}

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, height, scheme in ((1280, 800, "light"), (1280, 800, "dark"), (390, 844, "light")):
        context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
        page, now, errors, sent = context.new_page(), {}, [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin="http://localhost")
        page.route("http://localhost/", lambda r: r.fulfill(path=STATIC / "index.html"))
        page.route("**/static/*", lambda r: r.fulfill(path=STATIC / r.request.url.rsplit("/", 1)[1]))
        page.route("**/api/status", lambda r: r.fulfill(json=now["data"]))

        def search(route):
            sent.append(json.loads(route.request.post_data))
            route.fulfill(json={})

        page.route("**/api/search", search)
        for name, (data, texts) in STATES.items():
            now["data"] = data
            page.goto("http://localhost/")
            page.wait_for_function("app")
            body = page.inner_text("body")
            for text in texts:
                assert text in body, f"{name}: {text!r} is missing from {body}"
            assert "0 plates" not in body and "Saman" not in body, name
            assert not any(t in body for t in ("Ralat sistem", "boom", "Technical", "Series opened", "Available\n")), (
                f"{name} shows diagnostics"
            )
            if data["search"]["found"]:
                box = page.locator("#list .plate").first.bounding_box()
                assert box["y"] + box["height"] < 440, f"{name}: the first result is at {box}"
            assert page.evaluate("document.documentElement.scrollWidth") <= width, f"{name} is wider than the screen"
            if SHOTS:
                page.screenshot(path=f"{SHOTS}/{name}-{width}-{scheme}.png", full_page=True)

        # New matches must not move, replace or unfocus the plates already on screen.
        now["data"] = snapshot(done=5, running=True, found=FOUND[:1], retry=("BETONG",))
        page.goto("http://localhost/")
        page.get_by_label("Copy SB 88 L").focus()
        page.evaluate("first = document.querySelector('#list li')")
        before = page.locator("#list li").first.bounding_box()
        now["data"] = snapshot(done=30, running=True, found=FOUND, retry=FAILED)
        page.wait_for_function("document.querySelectorAll('#list li').length === 6")
        assert page.locator("#list li").first.bounding_box() == before
        assert page.evaluate(
            "document.querySelector('#list li') === first && document.activeElement.ariaLabel === 'Copy SB 88 L'"
        )
        assert page.locator("#list .plate").all_inner_texts() == [r["plate"] for r in FOUND]

        # Sorted lists wait until nobody is using them.
        now["data"] = snapshot(done=5, running=True, found=FOUND[:2])
        page.wait_for_function("document.querySelectorAll('#list li').length === 2")
        page.click("#sifted")
        page.select_option("#sort", "plate")
        page.keyboard.press("Escape")
        assert page.locator("#list .plate").all_inner_texts() == ["QMX 1234", "SB 88 L"]
        page.get_by_label("Copy QMX 1234").focus()
        now["data"] = snapshot(done=9, running=True, found=FOUND[:3])
        page.wait_for_function("document.querySelectorAll('#list li').length === 3")
        assert page.locator("#list .plate").all_inner_texts() == ["QMX 1234", "SB 88 L", "JYK 1234"]
        page.evaluate("document.activeElement.blur()")
        page.mouse.move(0, 0)
        page.wait_for_function("document.querySelector('#list .plate').textContent === 'JYK 1234'")
        page.evaluate("localStorage.clear()")

        now["data"] = STATES["partial"][0]
        page.goto("http://localhost/")
        page.click("#more")
        body = page.inner_text("#details")
        for text in (
            "27 checked, 5 to retry, 0 not reached",
            "Kedah: ABC 88",
            "KEDAH | ABC 88 | Ralat sistem",
            "Requires retry",
        ):
            assert text in body, f"{text!r} is missing from {body}"
        assert page.locator("#lead").evaluate("e => e.scrollWidth <= e.clientWidth")
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/details-{width}-{scheme}.png", full_page=True)
        page.click("#resume")
        page.wait_for_timeout(100)
        assert sent.pop() == {"digits": "88 1234", "areas": [], "prefixes": [], "resume": True}

        now["data"] = snapshot(done=32, found=FOUND)
        page.goto("http://localhost/")
        page.wait_for_selector("#list li")
        page.focus("#digits")
        page.evaluate("navigator.clipboard.writeText('007, 1234 88\\n1234')")
        page.keyboard.press("ControlOrMeta+v")
        page.wait_for_function("document.querySelectorAll('#chips .plate').length === 3")
        page.keyboard.type("9999 12 5")
        page.keyboard.press("Enter")
        assert "up to 5 numbers" in page.inner_text("#problem") and not sent
        page.get_by_label("Remove 88").click()
        page.keyboard.press("Enter")
        page.wait_for_function("recent.length === 1")
        assert sent == [{"digits": "7 1234 9999 12", "areas": [], "prefixes": []}], sent
        page.fill("#digits", "12a")
        page.click("#go")
        assert "isn't a number" in page.inner_text("#problem") and len(sent) == 1

        page.click("#sifted")
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/filter-{width}-{scheme}.png")
        page.select_option("#number", "88")
        assert page.locator("#list li").count() == 3
        page.select_option("#number", "")
        page.fill("#filter", "sarawak")
        assert page.inner_text("#count") == "1 of 6 plates" and page.inner_text("#sifted") == "Filtered"
        assert page.inner_text("#list .where") == "Mukah / Sibu, Sarawak"
        assert page.locator("#list .plate").all_inner_texts() == ["QMX 1234"]
        page.fill("#filter", "")
        page.select_option("#group", "number")
        page.select_option("#sort", "plate")
        assert page.locator("#list .plate").all_inner_texts() == [
            "JYK 1234",
            "MALAYSIA 1234",
            "QMX 1234",
            "KGA 88",
            "SB 88 L",
            "VSF 88",
        ]
        page.keyboard.press("Escape")
        page.get_by_label("Copy SB 88 L").click()
        page.get_by_text("Copied SB 88 L").wait_for()
        assert page.evaluate("navigator.clipboard.readText()") == "SB 88 L"
        page.get_by_label("Add to shortlist SB 88 L").click()
        assert page.evaluate("document.activeElement.ariaLabel") == "Remove from shortlist SB 88 L"
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/grouped-{width}-{scheme}.png", full_page=True)
        page.get_by_label("Show as list").click()
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/list-{width}-{scheme}.png", full_page=True)
        assert page.locator("#count").bounding_box()["height"] < 30, "the results heading wraps"
        page.get_by_label("Buy SB 88 L on mySIKAP").click()
        assert "isn't reserved" in page.inner_text("#buy")
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/buy-{width}-{scheme}.png")
        page.keyboard.press("Escape")
        page.click("#picked")
        page.get_by_label("All Sabah").check()
        assert page.inner_text("#picked") == "7 areas"
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/areas-{width}-{scheme}.png")

        now["data"] = snapshot(numbers=())
        page.goto("http://localhost/")
        page.click("#own")
        page.click("#copyprompt")
        page.get_by_role("button", name="Copied").wait_for()
        assert page.evaluate("navigator.clipboard.readText()") == page.locator("#prompt").text_content()
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/host-{width}-{scheme}.png")
        page.click("#closehost")
        page.get_by_text("1 shortlisted plate").wait_for()
        body = page.inner_text("body")
        assert (
            "Was available" in body
            and page.locator("#chips .plate").count() == 4
            and page.inner_text("#picked") == "7 areas"
        )
        assert not errors, errors
        print(f"ok  {len(STATES)} states and every control at {width}px, {scheme}")
print("\nAll checks passed.")
