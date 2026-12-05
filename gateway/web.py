"""
web.py — The gateway's web side: the webapp's pages and its JSON API.

    GET  /, /login, /password       the webapp's pages (static files)
    GET  /views/webapp/<name>.js    the webapp's own view for a tab (if any)
    GET  /views/feature/<name>.js   the feature's view, as the app sent it
    GET  /intros/<intro>/<clip>     a character intro's clip (logged in only)
    WS   /ws                        live: hello and states (see hub.py)
    POST /api/actions/<f>/<action>  a player's action: {field: value, …}
    GET  /api/me                    who this browser is (a guest without login)
    POST /api/login                 {user, password} → a session cookie
    POST /api/logout
    POST /api/password              {current, new}

A session is an HttpOnly, Secure, SameSite=Strict cookie, so scripts can't
read it and other sites can't send it. Over plain HTTP (``--http-port``, an
emergency fallback) it can't be Secure, so it has a name of its own: a
browser won't let a plain page overwrite a Secure cookie of the same name. POSTs to /api/ must be JSON, which a
plain HTML form on another site can't send either. A player still on their
initial password can only change it (``must_change``); the WebSocket
refuses them. A WebSocket opened by another site's page is refused too.

An action is checked here only as far as the gateway knows (logged in,
the table connected, an action the app offers, dm-only actions for the
dm, the rate limit); the app checks everything again with the game's
rules, and its answer is the reply.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import mimetypes
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .accounts import SESSION_IDLE, Account, AccountStore, password_problem
from .hub import CLOSE_PASSWORD, Hub
from .intros import Intros
from .throttle import RateLimit, Throttle

# Windows can map .js to text/plain in its registry; browsers refuse to
# run a module served like that (nosniff).
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

COOKIE = "tablescreen_session"
COOKIE_PLAIN = "tablescreen_session_plain"      # over plain HTTP: not Secure
FAIL_DELAY = 0.5                # seconds added to every failed password check
MAX_ACTION_BYTES = 16 * 1024    # an action's JSON body
MARKER = re.compile(r"^\[[+!i]\] ", re.MULTILINE)    # the console's [+]/[!]/[i]
WEBAPP = Path(__file__).resolve().parent / "webapp"

HEADERS = {
    # Only our own files; no inline scripts, no framing by other sites.
    "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'self';"
                               " frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
# No HSTS: with a self-signed certificate it would stop browsers from
# letting players accept the certificate warning.

log = logging.getLogger("gateway")


def create_app(accounts: AccountStore, bridge: Any, *, throttle: Optional[Throttle] = None,
               rate_limit: Optional[RateLimit] = None, fail_delay: float = FAIL_DELAY,
               intros: Optional[Intros] = None,
               background: tuple[Callable[[], Awaitable[None]], ...] = ()) -> FastAPI:
    """``bridge`` is the BridgeClient (or a stand-in with its attributes);
    ``background`` coroutines (the bridge client) run while the server does."""
    throttle = throttle or Throttle()
    rate_limit = rate_limit or RateLimit()
    hub = Hub(accounts, bridge, WEBAPP / "views", intros)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        tasks = [asyncio.create_task(job()) for job in (*background, hub.watch)]
        yield
        for task in tasks:
            task.cancel()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.hub = hub

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if (request.method == "POST" and path.startswith("/api/")
                and request.headers.get("content-type", "").split(";")[0].strip()
                != "application/json"):
            response: Response = JSONResponse({"error": "Send JSON."}, status_code=415)
        else:
            response = await call_next(request)
        response.headers.update(HEADERS)
        response.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else "no-cache"
        return response

    # ── Pages ─────────────────────────────────────────────────────────────

    def page(name: str):
        return lambda: FileResponse(WEBAPP / name, media_type="text/html")

    app.get("/", include_in_schema=False)(page("index.html"))
    app.get("/login", include_in_schema=False)(page("login.html"))
    app.get("/password", include_in_schema=False)(page("password.html"))
    app.mount("/static", StaticFiles(directory=WEBAPP / "static"), name="static")
    # The webapp's own views; the folder may hold none.
    app.mount("/views/webapp", StaticFiles(directory=WEBAPP / "views", check_dir=False),
              name="overrides")

    @app.get("/views/feature/{name}.js", include_in_schema=False)
    def feature_view(name: str) -> Response:
        source = bridge.views.get(name)
        if source is None:
            return Response("// no such view", status_code=404, media_type="text/javascript")
        return Response(source, media_type="text/javascript")

    @app.get("/intros/{name}/{file}", include_in_schema=False)
    def intro_file(name: str, file: str, request: Request) -> Response:
        # Only for accounts (the clips are large), and only what an intro names.
        account, _ = current(request)
        path = hub.intros.file(name, file) if account else None
        if path is None:
            return Response(status_code=404)
        return FileResponse(path)       # answers range requests, as video players need

    # ── Live ──────────────────────────────────────────────────────────────

    @app.websocket("/ws")
    async def live(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if origin and urlsplit(origin).netloc != websocket.headers.get("host"):
            await websocket.close()             # before accepting: a 403
            return
        token = websocket.cookies.get(cookie_name(websocket), "")
        account = await asyncio.to_thread(accounts.session, token) if token else None
        await websocket.accept()
        if account is not None and account.must_change:
            await websocket.close(CLOSE_PASSWORD)
            return
        page = hub.join(websocket, token if account else "", account)
        try:
            while True:                         # pages send nothing (actions are POSTs)
                if (await websocket.receive())["type"] == "websocket.disconnect":
                    break
        finally:
            hub.leave(page)

    # ── Helpers ───────────────────────────────────────────────────────────

    def encrypted(connection: Request | WebSocket) -> bool:
        return connection.url.scheme in ("https", "wss")

    def cookie_name(connection: Request | WebSocket) -> str:
        return COOKIE if encrypted(connection) else COOKIE_PLAIN

    def current(request: Request) -> tuple[Optional[Account], str]:
        token = request.cookies.get(cookie_name(request), "")
        return (accounts.session(token) if token else None), token

    def with_cookie(response: Response, request: Request, token: str) -> Response:
        response.set_cookie(cookie_name(request), token, max_age=SESSION_IDLE, path="/",
                            httponly=True, secure=encrypted(request), samesite="strict")
        return response

    def error(status: int, message: str) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status)

    async def json_body(request: Request, *keys: str) -> Optional[dict]:
        """The named text fields of a JSON object, or None."""
        try:
            data = await request.json()
        except ValueError:
            return None
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) for k in keys):
            return None
        return {k: data[k] for k in keys}

    async def wrong_password(name: str) -> JSONResponse:
        throttle.failed(name)
        await asyncio.sleep(fail_delay)
        return error(401, "Wrong name or password.")

    def locked(name: str) -> Optional[JSONResponse]:
        wait = throttle.wait(name)
        if wait:
            return error(429, f"Too many wrong passwords: try again in {math.ceil(wait)} s.")
        return None

    # ── API ───────────────────────────────────────────────────────────────

    @app.get("/api/me")
    async def me(request: Request) -> Response:
        account, token = current(request)
        if account is None:
            response = JSONResponse({"user": None, "role": "guest", "character": None,
                                     "must_change": False, "app_connected": bridge.connected})
            if token:
                response.delete_cookie(cookie_name(request), path="/")    # ended or unknown
            return response
        # The cookie's lifetime starts again, like the session's.
        return with_cookie(JSONResponse({**account.public(),
                                         "app_connected": bridge.connected}), request, token)

    @app.post("/api/login")
    async def login(request: Request) -> Response:
        data = await json_body(request, "user", "password")
        if data is None:
            return error(400, "Send a name and a password.")
        name = data["user"].strip()[:64]
        refused = locked(name)
        if refused:
            return refused
        account = await asyncio.to_thread(accounts.check_password, name, data["password"])
        if account is None:
            log.info("Failed login for %r.", name)
            return await wrong_password(name)
        throttle.succeeded(name)
        token = accounts.new_session(account.user)
        log.info("%s logged in.", account.user)
        return with_cookie(JSONResponse(account.public()), request, token)

    @app.post("/api/logout")
    async def logout(request: Request) -> Response:
        account, token = current(request)
        if token:
            accounts.end_session(token)
            hub.session_ended(token)
        if account:
            log.info("%s logged out.", account.user)
        response = JSONResponse({"ok": True})
        response.delete_cookie(cookie_name(request), path="/")
        return response

    @app.post("/api/password")
    async def change_password(request: Request) -> Response:
        account, token = current(request)
        if account is None:
            return error(401, "Log in first.")
        data = await json_body(request, "current", "new")
        if data is None:
            return error(400, "Send the current and the new password.")
        problem = password_problem(data["new"])
        if problem:
            return error(400, problem)
        if data["new"] == data["current"]:
            return error(400, "The new password must differ from the current one.")
        refused = locked(account.user)
        if refused:
            return refused
        if await asyncio.to_thread(accounts.check_password, account.user,
                                   data["current"]) is None:
            await wrong_password(account.user)
            return error(403, "Your current password is wrong.")
        throttle.succeeded(account.user)
        await asyncio.to_thread(accounts.set_password, account.user, data["new"], token)
        hub.password_changed(account.user, token)
        log.info("%s changed their password.", account.user)
        return JSONResponse({**accounts.get(account.user).public(),
                             "app_connected": bridge.connected})

    @app.post("/api/actions/{feature}/{action}")
    async def act(feature: str, action: str, request: Request) -> Response:
        account, _ = current(request)
        if account is None:
            return error(401, "Log in first.")
        if account.must_change:
            return error(403, "Change your password first.")
        body = await request.body()
        if len(body) > MAX_ACTION_BYTES:
            return error(413, "That's too much.")
        try:
            args = json.loads(body or b"{}")
        except ValueError:
            args = None
        if not isinstance(args, dict):
            return error(400, "Send the action's fields as a JSON object.")
        wait = rate_limit.allow(account.user)
        if wait:
            return error(429, f"Slow down: try again in {math.ceil(wait)} s.")
        if not bridge.connected:
            return error(503, "The table is offline.")
        offered = next((a for f in bridge.features if f["name"] == feature
                        for a in f.get("actions", []) if a.get("name") == action), None)
        if offered is None:
            return error(404, "There is no such action.")
        if offered.get("permission") == "dm" and account.role != "dm":
            return error(403, "Only the game master can do that.")
        caller = {"user": account.user, "role": account.role, "character": account.character}
        try:
            result = await bridge.action(feature, action, caller, args)
        except ConnectionError:
            return error(503, "The table is offline.")
        except TimeoutError:
            return error(504, "The table didn't answer.")
        message = MARKER.sub("", result["error"] or result["output"]).strip()
        log.info("%s: %s %s → %s", account.user, feature, action,
                 "done" if result["ok"] else f"refused ({message})")
        return JSONResponse({"ok": result["ok"], "message": message})

    return app
