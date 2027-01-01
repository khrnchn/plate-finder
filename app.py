"""Plate Finder's web server. Run: python app.py, then open http://127.0.0.1:8000"""

import asyncio
import os
import re
import secrets
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from plate_finder.finder import HEADLESS, Finder

STATIC = Path(__file__).parent / "static"
HOST = os.environ.get("BIND_HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
SESSION_COOKIE = "pf_sid"
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{16,64}")

finder = Finder()


@asynccontextmanager
async def lifespan(_: FastAPI):
    finder.connect()
    yield
    await finder.shutdown()


app = FastAPI(title="Plate finder", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def guard_and_identify(request: Request, call_next):
    """Stop other websites from driving this app, and give each visitor their own search."""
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
    response.headers["Cache-Control"] = "no-cache"  # so an update never mixes old and new files
    if new_session and not SESSION_ID.fullmatch(header_sid):
        secure = request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
        response.set_cookie(SESSION_COOKIE, sid, max_age=30 * 86400, httponly=True, samesite="lax", secure=secure)
    return response


def parse_numbers(text: str) -> list[str]:
    parts = [p for p in re.split(r"[\s,]+", text.strip()) if p]
    if not parts or len(parts) > 5 or not all(re.fullmatch(r"[0-9]{1,4}", p) and int(p) for p in parts):
        raise HTTPException(422, "Enter 1 to 5 numbers between 1 and 9999.")
    return list(dict.fromkeys(str(int(p)) for p in parts))


def parse_prefixes(values: list[str]) -> list[str]:
    prefixes = list(dict.fromkeys(v.strip().upper() for v in values if v.strip()))
    if not all(re.fullmatch(r"[A-Z0-9]{1,12}", p) for p in prefixes):
        raise HTTPException(422, "A plate prefix can only have letters and numbers, like VSF.")
    return prefixes


def snapshot(sid: str) -> dict:
    session = finder.sessions.get(sid)
    s = session["search"] if session else Finder.new_search([], [], [])
    running = s["running"]
    mine = finder.search_owner == sid
    return {
        "state": finder.state,
        "note": finder.note,
        "areas": finder.areas,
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
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
async def status(request: Request):
    return snapshot(request.state.sid)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return (
        request.headers.get("cf-connecting-ip")
        or request.headers.get("x-real-ip")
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


class SearchBody(BaseModel):
    digits: str
    areas: list[str] = []
    prefixes: list[str] = []
    resume: bool = False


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
    print(f"\n  Plate finder: http://{HOST}:{PORT}\n")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
