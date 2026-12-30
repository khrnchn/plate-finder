"""Local JPJ plate finder. Run: python app.py, then open http://127.0.0.1:8000"""

import asyncio
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from zk_client import FormLost, PlateClient, SessionExpired

BASE = os.environ.get("JPJ_BASE", "https://public.jpj.gov.my/public").rstrip("/")
PORT = int(os.environ.get("PORT", "8000"))
HEADLESS = os.environ.get("HEADLESS") == "1"  # only for the tests
PAUSE = float(os.environ.get("PAUSE", "0.5"))  # seconds between searches: be nice to JPJ
LOGIN_MINUTES = 10


def read_env() -> dict[str, str]:
    """Your own login from .env, if you made one. It is only typed into JPJ's login page."""
    path, found = Path(__file__).with_name(".env"), {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and not name.lstrip().startswith("#"):
                found[name.strip()] = value.strip().strip("\"'")
    return found


# Reads the widget tree once, right after the form opens.
SEED_JS = """() => {
  if (!window.zk || !zk.Desktop) return null;
  const list = [];
  const walk = w => { for (; w; w = w.nextSibling) { list.push(w); if (w.firstChild) walk(w.firstChild); } };
  Object.values(zk.Desktop.all).forEach(d => walk(d.firstChild));
  if (!list.some(w => w.id === 'seriesCategoryComboBoxId')) return null;
  return {
    desktop: Object.keys(zk.Desktop.all)[0],
    widgets: list.map(w => {
      const items = [];
      if (/Combobox$/.test(w.className))
        for (let c = w.firstChild; c; c = c.nextSibling) if (c.getLabel) items.push([c.getLabel(), c.uuid]);
      return { uuid: w.uuid, id: w.id || '', cls: w.className || '',
               label: /Button$/.test(w.className) ? w.getLabel() || '' : '', items };
    }),
  };
}"""

FIND_INPUT_JS = """name => [...document.querySelectorAll('input')]
  .find(e => window.zk && zk.Widget && (zk.Widget.$(e) || {}).id === name) || null"""

BANNER_JS = """() => {
  const d = document.createElement('div');
  d.textContent = 'Plate finder is using this session. Keep this window open, and go back to the app.';
  d.style.cssText = 'position:fixed;inset:0;z-index:2147483647;display:grid;place-items:center;' +
    'background:#111;color:#fff;font:600 22px system-ui;padding:40px;text-align:center';
  document.body.appendChild(d);
}"""


class Finder:
    def __init__(self):
        self.playwright = self.browser = self.context = self.page = None
        self.client: PlateClient | None = None
        self.state = "offline"  # offline | login | opening | ready | expired
        self.note = ""
        self.connecting: asyncio.Task | None = None
        self.job: asyncio.Task | None = None
        self.stop = False
        self.resume_on_login = False
        self.search = self._new_search([], [])

    @staticmethod
    def _new_search(numbers, only):
        return {
            "numbers": numbers, "only": only, "running": False, "complete": False,
            "error": "", "current": "", "areas_done": 0, "areas_total": 0,
            "checked": 0, "found": [], "unknown": [],
        }

    # ---- login window ------------------------------------------------------

    async def _launch(self):
        await self._close()
        self.playwright = self.playwright or await async_playwright().start()
        try:
            self.browser = await self.playwright.chromium.launch(channel="chrome", headless=HEADLESS)
        except BrowserError:
            self.browser = await self.playwright.chromium.launch(headless=HEADLESS)
        self.context = await self.browser.new_context(viewport={"width": 1280, "height": 800})
        self.page = await self.context.new_page()

    async def _close(self):
        self.client = None
        if self.browser:
            try:
                await self.browser.close()
            except BrowserError:
                pass
        self.browser = self.context = self.page = None

    async def shutdown(self):
        for task in (self.job, self.connecting):
            if task and not task.done():
                task.cancel()
        await self._close()
        if self.playwright:
            await self.playwright.stop()

    def connect(self):
        if not (self.connecting and not self.connecting.done()):
            self.connecting = asyncio.create_task(self._connect_guarded())

    async def _connect_guarded(self):
        try:
            self.state, self.note = "login", ""
            await self._launch()
            await self._open_form(LOGIN_MINUTES * 60)
            if self.resume_on_login:
                self.start(self.search["numbers"], self.search["only"], resume=True)
        except Exception as error:
            self.state = "offline"
            closed = "closed" in str(error).lower()
            self.note = "The login window was closed." if closed else str(error).splitlines()[0]
            await self._close()

    async def _prefill(self):
        """Type the ID and password from .env. The CAPTCHA and the login button stay with you."""
        env = read_env()
        if not (env.get("JPJ_ID") and env.get("JPJ_PASSWORD")):
            return
        found = {}
        for name in ("citizenPRId", "txtusername", "txtpassword", "inputCaptchaId"):
            handle = await self.page.evaluate_handle(FIND_INPUT_JS, name)
            found[name] = handle.as_element()
        if not all(found.values()):
            return
        if await found["txtpassword"].input_value() or await found["inputCaptchaId"].input_value():
            return  # already filled, or you are typing
        await found["citizenPRId"].check(timeout=3000)
        await found["txtusername"].fill(env["JPJ_ID"], timeout=3000)
        await found["txtpassword"].fill(env["JPJ_PASSWORD"], timeout=3000)
        await found["inputCaptchaId"].focus()

    async def _open_form(self, seconds: float, logged_in: bool = False):
        """Wait for the person to log in, then open the plate form and read its ids."""
        page = self.page
        await page.goto(BASE + ("/index.zul" if logged_in else "/"), wait_until="domcontentloaded")
        deadline = asyncio.get_running_loop().time() + seconds
        clicks = 0
        while asyncio.get_running_loop().time() < deadline:
            try:
                seed = await page.evaluate(SEED_JS)
                if seed:
                    await self._take_over(seed)
                    return
                if "login" in page.url:
                    if logged_in:
                        raise SessionExpired("JPJ logged you out")
                    await self._prefill()
                tab = page.get_by_text("Kenderaan", exact=True).first
                if "login" not in page.url and await tab.is_visible():
                    self.state = "opening"
                    if clicks < 3:
                        clicks += 1
                        await tab.click(timeout=5000)
                        await page.get_by_text("Tempahan No. Pendaftaran", exact=True).first.click(timeout=5000)
                        await page.wait_for_timeout(2000)
                    else:
                        self.note = "Couldn't open the form. In the JPJ window, click Kenderaan, then Tempahan No. Pendaftaran."
            except BrowserError:
                if page.is_closed():
                    raise
                # The page was navigating, or a click missed. Look again.
            await asyncio.sleep(0.7)
        raise TimeoutError("Timed out waiting for the login.")

    async def _take_over(self, seed: dict):
        """Keep the session but cut the page off, so its own idle timer can't interfere."""
        page, request = self.page, self.context.request
        await page.route("**/*", lambda route: route.abort())
        await page.evaluate(BANNER_JS)

        async def post(body: str, sequence: int) -> tuple[int, str]:
            reply = await request.post(
                BASE + "/zkau", data=body, timeout=30_000,
                headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8", "ZK-SID": str(sequence)},
            )
            return reply.status, await reply.text()

        self.client = PlateClient(seed, post)
        self.state, self.note = "ready", ""

    async def _reopen(self):
        """Get a fresh form in the same login. Raises SessionExpired if JPJ wants a login."""
        self.state = "opening"
        await self.page.unroute_all(behavior="ignoreErrors")
        try:
            await self._open_form(25, logged_in=True)
        except (BrowserError, TimeoutError) as error:
            raise SessionExpired("JPJ logged you out") from error

    # ---- searching ---------------------------------------------------------

    async def _robust(self, action):
        """Run one step. Retry hiccups, and reopen the form if our ids went stale."""
        for attempt in range(3):
            try:
                return await action()
            except FormLost:
                if attempt == 2:
                    raise
                await self._reopen()
            except (BrowserError, RuntimeError):
                if attempt == 2:
                    raise
                await asyncio.sleep(1.5)

    def start(self, numbers: list[str], only: list[str], resume: bool):
        if self.job and not self.job.done():
            raise HTTPException(409, "A search is already running.")
        if self.state != "ready":
            raise HTTPException(409, "Log in to JPJ first.")
        old = self.search
        keep = resume and old["numbers"] == numbers and old["only"] == only and not old["complete"]
        if not keep:
            self.search = self._new_search(numbers, only)
            self.checked: set[tuple] = set()
            self.seen: set[str] = {""}
        self.stop = self.resume_on_login = False
        self.search.update(running=True, error="", areas_done=0, unknown=[])
        self.job = asyncio.create_task(self._run())

    async def _run(self):
        s = self.search
        try:
            areas = await self._robust(lambda: self.client.areas())
            missing = [a for a in s["only"] if a not in areas]
            if missing:
                s["error"] = "JPJ has no area called " + ", ".join(missing)
                return
            areas = s["only"] or areas
            s["areas_total"] = len(areas)
            for area in areas:
                await self._search_area(area)
                if self.stop:
                    return
                s["areas_done"] += 1
            s["complete"] = not s["unknown"]
        except SessionExpired:
            self.state, self.client = "expired", None
            s["error"] = "JPJ logged you out before the search finished. Log in again and it will continue."
            self.resume_on_login = True
            self.connect()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            s["error"] = f"The search stopped early: {error}"
        finally:
            s["running"], s["current"] = False, ""

    async def _search_area(self, area: str):
        s = self.search
        s["current"] = area
        try:
            prefixes = await self._robust(lambda: self.client.prefixes(area))
        except SessionExpired:
            raise
        except Exception as error:
            s["unknown"].append({"area": area, "plate": "(all series)", "why": str(error)})
            return
        for prefix in prefixes:
            # On Continue, skip a series whose answers are all in already.
            if all((area, prefix, "*", n) in self.checked for n in s["numbers"]):
                continue
            s["current"] = f"{area}, {prefix}"
            try:
                suffixes = await self._robust(lambda: self.client.suffixes(area, prefix))
            except SessionExpired:
                raise
            except Exception as error:
                s["unknown"].append({"area": area, "plate": prefix, "why": str(error)})
                continue
            clean = True
            for suffix in suffixes or []:
                for number in s["numbers"]:
                    if self.stop:
                        return
                    clean &= await self._search_one(area, prefix, suffix, number)
                    await asyncio.sleep(PAUSE)
            if clean:
                self.checked.update((area, prefix, "*", n) for n in s["numbers"])

    async def _search_one(self, area, prefix, suffix, number) -> bool:
        s = self.search
        key = (area, prefix, suffix, number)
        if key in self.checked:
            return True
        plate = " ".join(p for p in (prefix, number, suffix) if p)
        try:
            for _ in range(2):
                result = await self._robust(lambda: self.client.search(*key))
                if result["status"] != "unknown":
                    break
            why = "JPJ gave no clear answer"
        except SessionExpired:
            raise
        except Exception as error:
            result, why = {"status": "unknown"}, str(error)
        if result["status"] == "unknown":
            s["unknown"].append({"area": area, "plate": plate, "why": why})
            return False
        self.checked.add(key)
        s["checked"] += 1
        if result["status"] == "available":
            if plate in self.seen:  # some areas share a series
                for row in s["found"]:
                    if row["plate"] == plate:
                        row["areas"].append(area)
            else:
                self.seen.add(plate)
                s["found"].append({
                    "plate": plate, "prefix": prefix, "number": number, "suffix": suffix,
                    "areas": [area], "price": result["price"],
                })
        return True


finder = Finder()


@asynccontextmanager
async def lifespan(_: FastAPI):
    finder.connect()
    yield
    await finder.shutdown()


app = FastAPI(title="Plate finder", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])


@app.middleware("http")
async def only_this_app(request: Request, call_next):
    """Other websites open in your browser must not be able to drive this app."""
    if request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        return JSONResponse({"detail": "Open the app directly."}, status_code=403)
    return await call_next(request)


def parse_numbers(text: str) -> list[str]:
    parts = [p for p in re.split(r"[\s,]+", text.strip()) if p]
    if not parts or len(parts) > 5 or not all(re.fullmatch(r"[0-9]{1,4}", p) and int(p) for p in parts):
        raise HTTPException(422, "Enter 1 to 5 numbers between 1 and 9999.")
    return list(dict.fromkeys(str(int(p)) for p in parts))


class SearchBody(BaseModel):
    digits: str
    areas: list[str] = []
    resume: bool = False


def snapshot() -> dict:
    return {"state": finder.state, "note": finder.note, "search": finder.search}


@app.get("/")
async def home():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/api/status")
async def status():
    return snapshot()


@app.post("/api/login")
async def login():
    if finder.search["running"]:
        raise HTTPException(409, "A search is running.")
    finder.connect()
    return {"ok": True}


@app.post("/api/search")
async def start_search(body: SearchBody):
    finder.start(parse_numbers(body.digits), body.areas, body.resume)
    return snapshot()


@app.post("/api/stop")
async def stop_search():
    finder.stop = True
    return {"ok": True}


@app.get("/plates")
async def plates(digits: str, area: str = ""):
    """Search and wait for the answer. Nationwide takes a few minutes."""
    finder.start(parse_numbers(digits), [area.upper()] if area else [], resume=False)
    await asyncio.shield(finder.job)
    return finder.search


if __name__ == "__main__":
    print(f"\n  Plate finder: http://127.0.0.1:{PORT}\n")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
