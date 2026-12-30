"""Every state of the page, with made-up answers for all 32 areas. Run: python tests/test_ui.py
Set SHOTS to a folder to save screenshots."""

import json
import os
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGE = Path(__file__).parent.parent / "index.html"
AREAS = """BEAUFORT,BETONG,BINTULU,JOHOR,KAPIT,KEDAH,KELANTAN,KENINGAU,KOTA KINABALU,KOTA SAMARAHAN,KUCHING,KUDAT,LAHAD DATU,
LAWAS,LIMBANG,MELAKA,MIRI,MUKAH,NEGERI SEMBILAN,PAHANG,PERAK,PERLIS,PULAU PINANG,SANDAKAN,SARIKEI,SELANGOR,SIBU,SRI AMAN,TAWAU,
TERENGGANU,WILAYAH PERSEKUTUAN KUALA LUMPUR,WILAYAH PERSEKUTUAN PUTRAJAYA""".replace("\n", "").split(",")
SHOTS = os.environ.get("SHOTS")


def plate(prefix, number, *areas, suffix=""):
    return {"plate": " ".join(p for p in (prefix, number, suffix) if p), "prefix": prefix, "number": number, "suffix": suffix,
            "areas": list(areas), "price": "300.00", "checked_at": time.time() - len(prefix) * 40}


FOUND = [plate("SB", "88", "SANDAKAN", suffix="L"), plate("QMX", "1234", "MUKAH", "SIBU"), plate("JYK", "1234", "JOHOR"),
         plate("KGA", "88", "KEDAH"), plate("MALAYSIA", "1234", "SELANGOR"), plate("VSF", "88", AREAS[30])]


def snapshot(state="ready", done=0, retry=(), running=False, found=(), numbers=("88", "1234"), error="", **top):
    areas = [{"name": n, "state": "retry" if n in retry else "done" if i < done else "pending", "checked": 0,
              "series_done": 0, "series_total": 0} for i, n in enumerate(AREAS)]
    current = ""
    if running:
        areas[done].update(state="searching", series_done=3, series_total=11)
        current = AREAS[done]
    finished = sum(a["state"] == "done" for a in areas)
    search = {"numbers": list(numbers), "only": [], "prefixes": [], "running": running, "complete": finished == 32, "error": error,
              "elapsed": 84.2, "current": current, "areas_done": finished, "areas_total": 32 if numbers else 0,
              "areas": areas if numbers else [], "checked": 210, "unavailable": 204, "found": list(found),
              "unknown": [{"area": a, "plate": "ABC 88", "why": "Ralat sistem"} for a in retry]}
    return {"state": state, "note": "", "areas": AREAS, "resuming": False, "stopping": False, "search": search} | top


STATES = {
    "offline": (snapshot("offline", numbers=()), ["Not connected", "Connect to mySIKAP"]),
    "login": (snapshot("login", numbers=()), ["Waiting for login", "Finish logging in"]),
    "ready": (snapshot(numbers=()), ["mySIKAP connected", "Ready to search"]),
    "searching-empty": (snapshot(done=5, running=True), ["Searching 6 of 32 registration areas", "Currently checking: Kedah", "No matches found yet"]),
    "searching": (snapshot(done=20, running=True, found=FOUND[:4]), ["Searching 21 of 32", "4 plates available so far", "1:24 elapsed"]),
    "complete": (snapshot(done=32, found=FOUND), ["Checked all 32 registration areas", "6 plates available", "204 confirmed unavailable"]),
    "no-matches": (snapshot(done=32), ["No matching plates", "mySIKAP has no plates on offer for 88, 1234 in any area"]),
    "stopped": (snapshot(done=12, found=FOUND[:2]), ["Stopped at 12 of 32", "20 not checked yet", "Resume"]),
    "partial": (snapshot(done=32, retry=("KEDAH", "PERAK", "SIBU", "TAWAU", "MIRI"), found=FOUND),
                ["Checked 27 of 32", "5 registration areas could not be verified.", "Retry failed checks"]),
    "partial-empty": (snapshot(done=32, retry=("KEDAH",)), ["Nothing found in the areas checked so far. 1 area still hasn't been fully checked."]),
    "expired": (snapshot("login", done=12, found=FOUND[:2], error="JPJ logged you out before the search finished.", resuming=True),
                ["Session expired", "Your session expired", "Paused at 12 of 32"]),
    "broke": (snapshot(done=12, error="The search stopped early: boom"), ["The search stopped because of a problem.", "Resume"]),
}

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, height, scheme in ((1280, 800, "light"), (1280, 800, "dark"), (390, 844, "light")):
        context = browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme)
        page, now, errors, sent = context.new_page(), {}, [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin="http://localhost")
        page.route("http://localhost/", lambda r: r.fulfill(path=PAGE, content_type="text/html"))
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
            assert page.evaluate("document.documentElement.scrollWidth") <= width, f"{name} is wider than the screen"
            if SHOTS:
                page.screenshot(path=f"{SHOTS}/{name}-{width}-{scheme}.png", full_page=True)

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

        page.select_option("#number", "88")
        assert page.locator("#list li").count() == 3
        page.select_option("#number", "")
        page.fill("#filter", "sarawak")
        assert page.inner_text("#list .where") == "Mukah / Sibu, Sarawak"
        assert page.locator("#list .plate").all_inner_texts() == ["QMX 1234"]
        page.fill("#filter", "")
        page.select_option("#group", "number")
        page.select_option("#sort", "plate")
        assert page.locator("#list .plate").all_inner_texts() == ["JYK 1234", "MALAYSIA 1234", "QMX 1234", "KGA 88", "SB 88 L", "VSF 88"]
        page.get_by_label("Copy SB 88 L").click()
        page.get_by_text("Copied SB 88 L").wait_for()
        assert page.evaluate("navigator.clipboard.readText()") == "SB 88 L"
        page.get_by_label("Shortlist SB 88 L").click()
        assert page.evaluate("document.activeElement.ariaLabel") == "Remove SB 88 L from shortlist"
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/grouped-{width}-{scheme}.png", full_page=True)
        page.get_by_role("button", name="List view").click()
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/list-{width}-{scheme}.png", full_page=True)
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
        page.get_by_text("1 shortlisted plate").wait_for()
        body = page.inner_text("body")
        assert "Was available" in body and page.locator("#chips .plate").count() == 4 and page.inner_text("#picked") == "7 areas"
        assert not errors, errors
        print(f"ok  {len(STATES)} states and every control at {width}px, {scheme}")
print("\nAll checks passed.")
