"""Local JPJ plate finder. Run: python app.py, then open http://127.0.0.1:8000"""

import asyncio
import os
import re
import secrets
import time
from collections import deque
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

import captcha

BASE = os.environ.get("JPJ_BASE", "https://public.jpj.gov.my/public").rstrip("/")
PORT = int(os.environ.get("PORT", "8000"))
HEADLESS = os.environ.get("HEADLESS") == "1"  # only for the tests
PAUSE = float(os.environ.get("PAUSE", "0.5"))  # seconds between searches: be nice to JPJ
LOGIN_MINUTES = 10
CAPTCHA_ATTEMPTS = 6
SEARCH_LIMIT_PER_IP = int(os.environ.get("SEARCH_LIMIT_PER_IP", "10"))
SEARCH_LIMIT_PER_IP_WINDOW = int(os.environ.get("SEARCH_LIMIT_PER_IP_WINDOW", "600"))
SEARCH_LIMIT_GLOBAL = int(os.environ.get("SEARCH_LIMIT_GLOBAL", "60"))
SEARCH_LIMIT_GLOBAL_WINDOW = int(os.environ.get("SEARCH_LIMIT_GLOBAL_WINDOW", "3600"))
SESSION_COOKIE = "pf_sid"
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]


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

CAPTCHA_JS = """() => {
  const imgs = [...document.images].filter(i => /captcha/i.test(i.src) && i.offsetParent !== null);
  return imgs.length ? imgs[imgs.length - 1].src : '';
}"""

MODAL_JS = """() => [...document.querySelectorAll('.z-window-modal,.z-window-highlighted,.z-errbox')]
  .filter(e => e.offsetHeight).map(e => e.innerText).join(' ')"""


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
        self._login_tried = False
        self.areas: list[str] = []
        self.search = self._new_search([], [], [])
        self.search_owner = ""
        self.sessions: dict[str, dict] = {}
        self.queue = deque()
        self.search_starts = deque()
        self.search_starts_by_ip: dict[str, deque] = {}

    @staticmethod
    def _new_search(numbers, only, prefixes):
        return {
            "numbers": numbers, "only": only, "prefixes": prefixes,
            "running": False, "queued": False, "complete": False, "error": "", "elapsed": 0.0,
            "current": "", "areas_done": 0, "areas_total": 0,
            "areas": [],  # one per area. state: pending | searching | done | retry
            "checked": 0, "unavailable": 0, "found": [], "unknown": [],
        }

    # ---- login window ------------------------------------------------------

    async def _launch(self):
        await self._close()
        self.playwright = self.playwright or await async_playwright().start()
        if HEADLESS:
            self.browser = await self.playwright.chromium.launch(headless=True)
        else:
            try:
                self.browser = await self.playwright.chromium.launch(channel="chrome", headless=False)
            except BrowserError:
                self.browser = await self.playwright.chromium.launch(headless=False)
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
            self._login_tried = False
            self.connecting = asyncio.create_task(self._connect_guarded())

    async def _connect_guarded(self):
        try:
            self.state, self.note = "login", ""
            await self._launch()
            await self._open_form(LOGIN_MINUTES * 60)
            self.areas = await self.client.areas()
            self.state = "ready"
            if self.resume_on_login:
                self._start_search(self.search_owner)
        except Exception as error:
            self.state = "offline"
            closed = "closed" in str(error).lower()
            self.note = "The login window was closed." if closed else str(error).splitlines()[0]
            await self._close()

    async def _type_into(self, element, text: str):
        await element.click()
        await self.page.keyboard.press("ControlOrMeta+a")
        await self.page.keyboard.press("Backspace")
        await self.page.keyboard.type(text, delay=10)

    async def _try_login(self):
        """Type the ID and password from .env, read the CAPTCHA and press Log Masuk."""
        if self._login_tried:
            return
        env = read_env()
        if not (env.get("JPJ_ID") and env.get("JPJ_PASSWORD")):
            self._login_tried = True
            if HEADLESS:
                raise RuntimeError("JPJ_ID and JPJ_PASSWORD are not set.")
            return
        found = {}
        for name in ("citizenPRId", "txtusername", "txtpassword", "inputCaptchaId"):
            handle = await self.page.evaluate_handle(FIND_INPUT_JS, name)
            found[name] = handle.as_element()
        if not all(found.values()):
            return
        if any([await found[n].input_value() for n in ("txtusername", "txtpassword", "inputCaptchaId")]):
            self._login_tried = True  # someone is already typing
            return
        self._login_tried = True
        for _ in range(CAPTCHA_ATTEMPTS):
            if "login" not in self.page.url:
                return
            radio = (await self.page.evaluate_handle(FIND_INPUT_JS, "citizenPRId")).as_element()
            if radio:
                await radio.check(timeout=3000)
            for name, value in (("txtusername", env["JPJ_ID"]), ("txtpassword", env["JPJ_PASSWORD"])):
                element = (await self.page.evaluate_handle(FIND_INPUT_JS, name)).as_element()
                if not element:
                    return
                await self._type_into(element, value)
            src = await self.page.evaluate(CAPTCHA_JS)
            if not src:  # the fake site used by the tests has no CAPTCHA image
                return
            try:
                reply = await self.context.request.get(src)
                code = await asyncio.to_thread(captcha.solve, await reply.body()) if reply.ok else ""
            except Exception:
                code = ""
            captcha_input = (await self.page.evaluate_handle(FIND_INPUT_JS, "inputCaptchaId")).as_element()
            if not captcha_input:
                return
            if not code or len(code) != 5 or not code.isalnum():
                await self._refresh_captcha(src)
                continue
            await self._type_into(captcha_input, code)
            await self.page.get_by_role("button", name="Log Masuk", exact=True).last.click()
            outcome = await self._wait_login(src)
            if outcome == "ok":
                return
            if outcome != "captcha":
                if HEADLESS:
                    raise RuntimeError("JPJ login failed (check JPJ_ID and JPJ_PASSWORD).")
                return  # wrong ID or password, or something else: leave it for the person
            await self._refresh_captcha(src)
        if HEADLESS:
            raise RuntimeError("JPJ login failed after retrying the CAPTCHA.")

    async def _wait_login(self, src: str) -> str:
        loop = asyncio.get_running_loop()
        end = loop.time() + 15
        while loop.time() < end:
            try:
                if "login" not in self.page.url:
                    return "ok"
                text = (await self.page.evaluate(MODAL_JS) or "").lower()
            except BrowserError:
                return "other"
            if "sekuriti" in text or "captcha" in text:
                return "captcha"
            if text.strip():
                return "other"
            await asyncio.sleep(0.25)
        return "other"

    async def _dismiss_modal(self):
        for label in ("Tutup", "OK"):
            button = self.page.get_by_role("button", name=label, exact=True)
            if await button.count():
                await button.last.click()
                await asyncio.sleep(0.2)
                return

    async def _wait_new_captcha(self, old_src: str):
        loop = asyncio.get_running_loop()
        end = loop.time() + 3
        while loop.time() < end:
            try:
                if await self.page.evaluate(CAPTCHA_JS) != old_src:
                    return
            except BrowserError:
                return
            await asyncio.sleep(0.15)

    async def _refresh_captcha(self, old_src: str):
        await self._dismiss_modal()
        reset = self.page.locator("button:has(img[src*='refresh'])")
        if await reset.count():
            await reset.last.click()
        await self._wait_new_captcha(old_src)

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
                    await self._try_login()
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
        self.note = ""

    async def _reopen(self):
        """Get a fresh form in the same login. Raises SessionExpired if JPJ wants a login."""
        self.state = "opening"
        await self.page.unroute_all(behavior="ignoreErrors")
        try:
            await self._open_form(25, logged_in=True)
        except (BrowserError, TimeoutError) as error:
            raise SessionExpired("JPJ logged you out") from error
        self.state = "ready"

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

    def _check_search_rate(self, client_ip: str):
        if not client_ip:
            return
        now = time.monotonic()
        ip_starts = self.search_starts_by_ip.setdefault(client_ip, deque())
        for starts, window in (
            (self.search_starts, SEARCH_LIMIT_GLOBAL_WINDOW),
            (ip_starts, SEARCH_LIMIT_PER_IP_WINDOW),
        ):
            while starts and starts[0] <= now - window:
                starts.popleft()
        if len(self.search_starts) >= SEARCH_LIMIT_GLOBAL or len(ip_starts) >= SEARCH_LIMIT_PER_IP:
            raise HTTPException(429, "Too many searches. Please wait a bit and try again.")
        self.search_starts.append(now)
        ip_starts.append(now)
        if len(self.search_starts_by_ip) > 200:
            cutoff = now - SEARCH_LIMIT_PER_IP_WINDOW
            for ip, starts in list(self.search_starts_by_ip.items()):
                if ip != client_ip and (not starts or starts[-1] <= cutoff):
                    del self.search_starts_by_ip[ip]

    def _start_search(self, owner: str):
        session = self.sessions[owner]
        self.search = session["search"]
        self.checked = session["checked"]
        self.search_owner = owner
        self.stop = self.resume_on_login = False
        self.search.update(running=True, queued=False, error="")
        started, before = time.monotonic(), self.search["elapsed"]
        self.elapsed = lambda: before + time.monotonic() - started
        self.job = asyncio.create_task(self._run())

    def start(
        self,
        numbers: list[str],
        only: list[str],
        prefixes: list[str],
        resume: bool,
        client_ip: str = "",
        owner: str = "",
    ):
        if self.state != "ready":
            raise HTTPException(409, "Log in to JPJ first.")
        missing = [a for a in only if a not in self.areas]
        if missing:
            raise HTTPException(422, "JPJ has no area called " + ", ".join(missing) + ".")
        busy = bool(self.job and not self.job.done())
        if busy and self.search_owner == owner and self.search["running"]:
            raise HTTPException(409, "A search is already running.")
        session = self.sessions.get(owner)
        old = session["search"] if session else None
        same = old is not None and (old["numbers"], old["only"], old["prefixes"]) == (numbers, only, prefixes)
        if old is not None and old.get("queued"):
            if resume and same:
                return
            raise HTTPException(409, "A search is already waiting to run.")
        resuming = bool(resume and same and not old["complete"])
        if not resuming:
            self._check_search_rate(client_ip)
            search = self._new_search(numbers, only, prefixes)
            search["areas"] = [
                {"name": name, "state": "pending", "checked": 0, "series_done": 0, "series_total": 0}
                for name in only or self.areas
            ]
            search["areas_total"] = len(search["areas"])
            checked = set()
            self.sessions[owner] = {"search": search, "checked": checked, "updated": time.time()}
            if len(self.sessions) > 200:
                keep = {owner, self.search_owner, *self.queue}
                stale = sorted(
                    (sid for sid in self.sessions if sid not in keep),
                    key=lambda sid: self.sessions[sid]["updated"],
                )
                for sid in stale[: len(self.sessions) - 200]:
                    del self.sessions[sid]
        else:
            search = old
            checked = session["checked"]
            session["updated"] = time.time()
        if busy:
            search["queued"] = True
            search["running"] = False
            if owner not in self.queue:
                self.queue.append(owner)
            return
        self._start_search(owner)

    async def _run(self):
        """Search every area that isn't done yet, so Resume and Retry are the same thing."""
        s = self.search
        cancelled = False
        try:
            for area in s["areas"]:
                if area["state"] == "done":
                    continue
                if self.stop:
                    return
                s["current"], area["state"] = area["name"], "searching"
                s["unknown"] = [u for u in s["unknown"] if u["area"] != area["name"]]
                finished = await self._search_area(area)
                failed = any(u["area"] == area["name"] for u in s["unknown"])
                area["state"] = "retry" if failed else "done" if finished else "pending"
                s["areas_done"] = sum(a["state"] == "done" for a in s["areas"])
            s["complete"] = s["areas_done"] == s["areas_total"]
        except SessionExpired:
            self.state, self.client = "expired", None
            s["error"] = "JPJ logged you out before the search finished. Log in again and it will continue."
            self.resume_on_login = True
            self.connect()
        except asyncio.CancelledError:
            cancelled = True
            raise
        except Exception as error:
            s["error"] = f"The search stopped early: {error}"
        finally:
            for area in s["areas"]:
                if area["state"] == "searching":
                    area["state"] = "pending"
            s["running"], s["queued"], s["current"], s["elapsed"] = False, False, "", self.elapsed()
            if not cancelled and not self.resume_on_login:
                while self.queue:
                    owner = self.queue.popleft()
                    session = self.sessions.get(owner)
                    if session and session["search"].get("queued"):
                        self._start_search(owner)
                        break

    async def _search_area(self, area: dict) -> bool:
        """True when every series was visited, False when Stop cut it short."""
        s, name = self.search, area["name"]
        try:
            prefixes = await self._robust(lambda: self.client.prefixes(name))
        except SessionExpired:
            raise
        except Exception as error:
            s["unknown"].append({"area": name, "plate": "", "why": f"Couldn't read the series list: {error}"})
            return True
        await asyncio.sleep(PAUSE)
        if s["prefixes"]:
            prefixes = [p for p in prefixes if p.upper().startswith(tuple(s["prefixes"]))]
        area["series_done"], area["series_total"] = 0, len(prefixes)
        for prefix in prefixes:
            if self.stop:
                return False
            # When resuming, skip a series whose answers are all in already.
            if not all((name, prefix, "*", n) in self.checked for n in s["numbers"]):
                if not await self._search_series(area, prefix):
                    return False
            area["series_done"] += 1
        return True

    async def _search_series(self, area: dict, prefix: str) -> bool:
        """False when Stop cut it short."""
        s, name = self.search, area["name"]
        try:
            suffixes = await self._robust(lambda: self.client.suffixes(name, prefix))
        except SessionExpired:
            raise
        except Exception as error:
            s["unknown"].append({"area": name, "plate": prefix, "why": f"Couldn't open this series: {error}"})
            return True
        if suffixes is None:  # JPJ says the series isn't open, so none of its plates are on offer
            s["unavailable"] += len(s["numbers"])
            suffixes = []
        clean = True
        for suffix in suffixes:
            for number in s["numbers"]:
                if self.stop:
                    return False
                clean &= await self._search_one(area, prefix, suffix, number)
                await asyncio.sleep(PAUSE)
        if clean:
            self.checked.update((name, prefix, "*", n) for n in s["numbers"])
        return True

    async def _search_one(self, area: dict, prefix: str, suffix: str, number: str) -> bool:
        s, name = self.search, area["name"]
        key = (name, prefix, suffix, number)
        if key in self.checked:
            return True
        plate = " ".join(p for p in (prefix, number, suffix) if p)
        try:
            for _ in range(2):
                result = await self._robust(lambda: self.client.search(*key))
                if result["status"] != "unknown":
                    break
            why = self.client.last_popup or "JPJ gave no clear answer"
        except SessionExpired:
            raise
        except Exception as error:
            result, why = {"status": "unknown"}, str(error)
        if result["status"] == "unknown":
            s["unknown"].append({"area": name, "plate": plate, "why": why})
            return False
        self.checked.add(key)
        s["checked"] += 1
        area["checked"] += 1
        if result["status"] != "available":
            # "closed" here means the series only comes with a suffix, so it was never a plate.
            s["unavailable"] += result["status"] == "taken"
            return True
        for row in s["found"]:
            if row["plate"] == plate:  # some areas share a series
                row["areas"].append(name)
                row["checked_at"] = time.time()
                return True
        s["found"].append({
            "plate": plate, "prefix": prefix, "number": number, "suffix": suffix,
            "areas": [name], "price": result["price"], "checked_at": time.time(),
        })
        return True


finder = Finder()


@asynccontextmanager
async def lifespan(_: FastAPI):
    finder.connect()
    yield
    await finder.shutdown()


app = FastAPI(title="Plate finder", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)


@app.middleware("http")
async def only_this_app(request: Request, call_next):
    """Other websites open in your browser must not be able to drive this app."""
    if request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        # Links opened from chat apps arrive as cross-site GETs; only block state-changing calls.
        if request.method not in ("GET", "HEAD") or request.url.path == "/plates":
            return JSONResponse({"detail": "Open the app directly."}, status_code=403)
    header_sid = request.headers.get("x-plate-session", "")
    sid = header_sid if SESSION_ID.fullmatch(header_sid) else request.cookies.get(SESSION_COOKIE, "")
    new_session = not SESSION_ID.fullmatch(sid)
    if new_session:
        sid = secrets.token_urlsafe(24)
    request.state.sid = sid
    response = await call_next(request)
    if new_session and not SESSION_ID.fullmatch(header_sid):
        secure = request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
        response.set_cookie(
            SESSION_COOKIE, sid, max_age=30 * 86400, httponly=True, samesite="lax", secure=secure
        )
    return response


def parse_numbers(text: str) -> list[str]:
    parts = [p for p in re.split(r"[\s,]+", text.strip()) if p]
    if not parts or len(parts) > 5 or not all(re.fullmatch(r"[0-9]{1,4}", p) and int(p) for p in parts):
        raise HTTPException(422, "Enter 1 to 5 numbers between 1 and 9999.")
    return list(dict.fromkeys(str(int(p)) for p in parts))


class SearchBody(BaseModel):
    digits: str
    areas: list[str] = []
    prefixes: list[str] = []
    resume: bool = False


def parse_prefixes(values: list[str]) -> list[str]:
    prefixes = list(dict.fromkeys(v.strip().upper() for v in values if v.strip()))
    if not all(re.fullmatch(r"[A-Z0-9]{1,12}", p) for p in prefixes):
        raise HTTPException(422, "A plate prefix can only have letters and numbers, like VSF.")
    return prefixes


def snapshot(sid: str) -> dict:
    session = finder.sessions.get(sid)
    s = session["search"] if session else Finder._new_search([], [], [])
    running = s["running"]
    mine = finder.search_owner == sid
    return {
        "state": finder.state, "note": finder.note, "areas": finder.areas,
        "auto_login": HEADLESS,
        "resuming": bool(mine and finder.resume_on_login),
        "stopping": bool(mine and finder.stop and running),
        "search": {
            **s,
            "elapsed": finder.elapsed() if mine and running and finder.search is s else s["elapsed"],
        },
    }


@app.get("/")
async def home():
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/api/status")
async def status(request: Request):
    return snapshot(request.state.sid)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return (
        request.headers.get("cf-connecting-ip")
        or forwarded.split(",")[0].strip()
        or (request.client.host if request.client else "")
    )


@app.post("/api/login")
async def login():
    if finder.search["running"]:
        raise HTTPException(409, "A search is running.")
    if finder.state == "ready" and not finder.resume_on_login:
        return {"ok": True}
    finder.connect()
    return {"ok": True}


@app.post("/api/search")
async def start_search(request: Request, body: SearchBody):
    sid = request.state.sid
    finder.start(
        parse_numbers(body.digits),
        body.areas,
        parse_prefixes(body.prefixes),
        body.resume,
        client_ip(request),
        owner=sid,
    )
    return snapshot(sid)


@app.post("/api/stop")
async def stop_search(request: Request):
    sid = request.state.sid
    if finder.search_owner == sid and finder.search["running"]:
        finder.stop = True
    elif sid in finder.queue:
        finder.queue = deque(owner for owner in finder.queue if owner != sid)
        session = finder.sessions.get(sid)
        if session:
            session["search"]["queued"] = False
    return {"ok": True}


@app.get("/plates")
async def plates(request: Request, digits: str, area: str = "", prefix: str = ""):
    """Search and wait for the answer. Nationwide takes a few minutes."""
    areas = [a.strip().upper() for a in area.split(",") if a.strip()]
    sid = request.state.sid
    finder.start(
        parse_numbers(digits),
        areas,
        parse_prefixes(prefix.split(",")),
        resume=False,
        client_ip=client_ip(request),
        owner=sid,
    )
    while True:
        s = snapshot(sid)["search"]
        if not (s["running"] or s["queued"]):
            return s
        job = finder.job
        if not job or job.done():
            return s
        await asyncio.shield(job)


if __name__ == "__main__":
    print(f"\n  Plate finder: http://127.0.0.1:{PORT}\n")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
