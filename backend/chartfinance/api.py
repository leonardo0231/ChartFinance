import asyncio
import inspect
import logging
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from time import perf_counter

from fastapi import Body, FastAPI, Header, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .config import Config
from .market import Market
from .market_brief import BriefRequest, ChartAnalysisRequest, MarketBrief
from .mirror import Mirrors, PAIRING_CODE
from .research import Research
from .session import COOKIE, SESSION_TTL, Sessions
from .storage import migrate, read_workspace, write_workspace
from .trading import Trading

WEB = Path(__file__).resolve().parents[2] / "web" / "dist"
LOG = logging.getLogger("chartfinance")


class Problem(Exception):
    def __init__(self, status, code, message, details=None):
        self.status, self.code, self.message, self.details = status, code, message, details


def error(request, status, code, message, details=None):
    request.state.problem_code = code
    return JSONResponse(
        {"code": code, "message": message, "details": details,
         "correlation_id": getattr(request.state, "correlation_id", None)},
        status_code=status,
    )


def create_app(config: Config | None = None) -> FastAPI:
    config = config or Config.from_env()
    sessions = Sessions(config.home)
    mirrors = Mirrors()
    hosts = {origin.removeprefix("http://") for origin in config.origins}

    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(migrate, config.db)
        market = Market(config.db, source=config.source, terminal=config.terminal, mt5_utc_offset=config.mt5_utc_offset)
        research = Research(config.db, market)
        trading = Trading(config.db, market, research, mt5_utc_offset=market.mt5_utc_offset)
        app.state.services = {"market": market, "research": research, "trading": trading,
                              "market_brief": MarketBrief(market, research, config.llm_api_key)}
        await market.start()
        try:
            await research.start()
            await trading.start()
            yield
        finally:
            await trading.stop()
            await research.stop()
            await market.stop()

    app = FastAPI(title="ChartFinance MT5", lifespan=lifespan, docs_url=None,
                  redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        request.state.correlation_id = uuid.uuid4().hex
        origin = request.headers.get("origin")
        session = sessions.get(request.cookies.get(COOKIE))
        api = request.url.path.startswith("/api/")
        write = request.method not in {"GET", "HEAD", "OPTIONS"}
        bootstrap = request.url.path == "/api/v1/session" and request.method == "POST"
        mirror_read = request.url.path == "/api/v1/mt5-mirror/feed" and request.method == "GET"
        host = request.headers.get("host")
        # MT5 WebRequest omits the port from Host even when connecting to a non-default port.
        native_mirror = (mirror_read and host == "127.0.0.1" and not origin
                         and request.client is not None and request.client.host == "127.0.0.1")
        if host not in hosts and not native_mirror:
            return error(request, 403, "HOST_DENIED", "Use the local launcher address.")
        if (origin and origin not in config.origins) or (api and write and not origin):
            return error(request, 403, "ORIGIN_DENIED", "Use this workspace from its local page.")
        if api and request.url.path != "/api/health" and not bootstrap and not mirror_read and session is None:
            return error(request, 401, "SESSION_REQUIRED", "Open the workspace with the local launcher.")
        if api and write and not bootstrap and not secrets.compare_digest(
            request.headers.get("x-csrf-token", "").encode(), session.csrf.encode()
        ):
            return error(request, 403, "CSRF_DENIED", "Reload the workspace session.")
        if api and write:
            length = request.headers.get("content-length", "0")
            if "transfer-encoding" in request.headers or not length.isascii() or not length.isdecimal():
                return error(request, 400, "BODY_LENGTH", "Use a request with a fixed body length.")
            if len(length) > 7 or int(length) > 1_048_576:
                return error(request, 413, "BODY_TOO_LARGE", "Request body exceeds 1 MiB.")
        request.state.session = session
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if api or request.url.path == "/" or response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        if not config.dev:
            policy = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                f"connect-src 'self' ws://127.0.0.1:{config.port}; worker-src 'self' blob:; "
                "img-src 'self' data:; font-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
            )
            if re.fullmatch(r"/assets/pine-worker-[\w-]+\.js", request.url.path):
                # PineTS compiles the bundled sources in this static worker only.
                policy = "default-src 'none'; script-src 'self' 'unsafe-eval'; connect-src 'none'"
            response.headers["Content-Security-Policy"] = policy
        return response

    @app.middleware("http")
    async def observe_api(request: Request, call_next):
        if not request.url.path.startswith("/api/") or request.url.path == "/api/health":
            return await call_next(request)
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "(unmatched)")
            level = logging.ERROR if status >= 500 else logging.WARNING if status >= 400 else logging.INFO
            LOG.log(level, "http method=%s route=%s status=%d duration_ms=%d code=%s request=%s",
                    request.method if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"} else "OTHER",
                    route, status, round((perf_counter() - start) * 1000),
                    getattr(request.state, "problem_code", "-"), getattr(request.state, "correlation_id", "-"))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        fields = [{"field": "/".join(map(str, item["loc"])), "message": item["msg"]} for item in exc.errors()]
        return error(request, 422, "INVALID_REQUEST", "Check the submitted fields.", fields)

    @app.exception_handler(Problem)
    async def domain_error(request, exc):
        return error(request, exc.status, exc.code, exc.message, exc.details)

    async def call(service, method, *args):
        fn = getattr(app.state.services[service], method)
        try:
            if inspect.iscoroutinefunction(fn):
                return await fn(*args)
            return await run_in_threadpool(fn, *args)
        except Exception as exc:
            if hasattr(exc, "code"):
                raise Problem(getattr(exc, "status", 400), exc.code,
                              getattr(exc, "message", str(exc)), getattr(exc, "details", None)) from exc
            if isinstance(exc, ValueError):
                raise Problem(422, "INVALID_INPUT", str(exc)) from exc
            LOG.error("operation_failed service=%s method=%s error=%s", service, method, type(exc).__name__)
            raise Problem(500, "OPERATION_FAILED", "The local operation failed. Check the service log.") from exc

    @app.get("/api/health")
    async def health():
        return {"status": "ok", "instance": config.instance, "market_brief_configured": bool(config.llm_api_key)}

    @app.post("/api/v1/session")
    async def exchange(request: Request, payload: dict = Body(...)):
        token = payload.get("ticket")
        result = sessions.exchange(token) if isinstance(token, str) else None
        if result is None:
            raise Problem(401, "TICKET_INVALID", "This launch link expired or was already used. Run the launcher again.")
        token, session = result
        response = JSONResponse({"csrf": session.csrf})
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=SESSION_TTL)
        return response

    @app.get("/api/v1/session")
    async def current_session(request: Request):
        return {"csrf": request.state.session.csrf}

    @app.get("/api/v1/status")
    async def status():
        market, trading = await asyncio.gather(call("market", "status"), call("trading", "status"))
        return {**market, "trading": trading}

    @app.get("/api/v1/symbols")
    async def symbols(q: str = Query("", max_length=60)):
        return await call("market", "symbols", q)

    @app.get("/api/v1/bars")
    async def bars(symbol: str, timeframe: str, start: int | None = Query(None, alias="from"),
                   end: int | None = Query(None, alias="to"), limit: int = Query(600, ge=1, le=5000),
                   cursor: int | None = None):
        return await call("market", "bars", symbol, timeframe, start, end, limit, cursor)

    @app.post("/api/v1/market-brief")
    async def market_brief(body: BriefRequest, request: Request):
        return await call("market_brief", "generate", body, request.state.correlation_id)

    @app.post("/api/v1/chart-analysis")
    async def chart_analysis(body: ChartAnalysisRequest, request: Request):
        return await call("market_brief", "capture_analysis", body, request.state.correlation_id)

    @app.get("/api/v1/market-brief/models")
    async def market_brief_models():
        return await call("market_brief", "models")

    @app.get("/api/v1/pine/bars")
    async def pine_bars(symbol: str, timeframe: str = Query(max_length=8),
                        end: int = Query(ge=1, le=4_102_444_800),
                        limit: int = Query(600, ge=1, le=5000)):
        return await call("market", "pine_bars", symbol, timeframe, end, limit)

    @app.get("/api/v1/ticks")
    async def ticks(symbol: str, start_msc: int, end_msc: int, limit: int = Query(50_000, ge=1, le=100_000)):
        return await call("market", "ticks", symbol, start_msc, end_msc, limit)

    @app.get("/api/v1/workspace")
    def workspace():
        return read_workspace(config.db)

    @app.put("/api/v1/workspace")
    def save_workspace(payload: dict = Body(...)):
        revision, document = payload.get("revision"), payload.get("document")
        if type(revision) is not int or not isinstance(document, dict):
            raise Problem(422, "WORKSPACE_INVALID", "Provide the workspace document and revision.")
        try:
            result = write_workspace(config.db, revision, document)
        except ValueError as exc:
            raise Problem(422, "WORKSPACE_INVALID", str(exc)) from exc
        if result is None:
            raise Problem(409, "WORKSPACE_CONFLICT", "The workspace changed in another tab. Reload to get the latest version.")
        return result

    @app.websocket("/api/v1/stream")
    async def stream(ws: WebSocket):
        if ws.headers.get("host") not in hosts or ws.headers.get("origin") not in config.origins:
            await ws.close(code=1008)
            return
        token = ws.cookies.get(COOKIE)
        if not sessions.get(token):
            await ws.close(code=1008)
            return
        await ws.accept()
        subscriptions = {}
        send_lock = asyncio.Lock()

        async def send(payload):
            async with send_lock:
                await asyncio.wait_for(ws.send_json(payload), 5)

        async def relay(queue):
            try:
                while sessions.get(token):
                    try:
                        payload = await asyncio.wait_for(queue.get(), 30)
                    except TimeoutError:
                        continue
                    await send(payload)
            except TimeoutError:
                await ws.close(code=1012)
            except (WebSocketDisconnect, RuntimeError, OSError):
                return

        try:
            while sessions.get(token):
                try:
                    msg = await asyncio.wait_for(ws.receive_json(), 60)
                except TimeoutError:
                    continue
                if not isinstance(msg, dict):
                    continue
                action = msg.get("type")
                if action == "ping":
                    await send({"type": "pong"})
                    continue
                symbol, timeframe = msg.get("symbol"), msg.get("timeframe")
                if not isinstance(symbol, str) or not isinstance(timeframe, str):
                    continue
                key = (symbol, timeframe)
                if action == "subscribe" and key not in subscriptions and len(subscriptions) < 16:
                    try:
                        queue, unsubscribe = await call("market", "subscribe", *key)
                        subscriptions[key] = (asyncio.create_task(relay(queue)), unsubscribe)
                    except Problem as exc:
                        await send({"type": "subscription.error", "symbol": symbol, "timeframe": timeframe,
                                    "code": exc.code, "message": exc.message})
                elif action == "unsubscribe" and key in subscriptions:
                    task, unsubscribe = subscriptions.pop(key)
                    task.cancel()
                    result = unsubscribe()
                    if inspect.isawaitable(result):
                        await result
        except (WebSocketDisconnect, RuntimeError, ValueError):
            pass
        finally:
            for task, unsubscribe in subscriptions.values():
                task.cancel()
                result = unsubscribe()
                if inspect.isawaitable(result):
                    await result
            await asyncio.gather(*(task for task, _ in subscriptions.values()), return_exceptions=True)

    @app.get("/api/v1/scripts")
    async def scripts():
        return await call("research", "list_scripts")

    @app.post("/api/v1/scripts", status_code=201)
    async def create_script(body: dict):
        return await call("research", "create_script", body)

    @app.get("/api/v1/scripts/{id}")
    async def script(id: str):
        return await call("research", "get_script", id)

    @app.put("/api/v1/scripts/{id}/draft")
    async def draft(id: str, body: dict):
        return await call("research", "save_draft", id, body)

    @app.post("/api/v1/scripts/{id}/validate")
    async def validate(id: str, body: dict):
        return await call("research", "validate", id, body)

    @app.post("/api/v1/scripts/{id}/revisions", status_code=201)
    async def revision(id: str, body: dict):
        return await call("research", "save_revision", id, body)

    @app.post("/api/v1/previews")
    async def preview(body: dict):
        return await call("research", "preview", body)

    @app.put("/api/v1/mt5-mirror")
    async def publish_mirror(request: Request, x_mirror_code: str = Header(pattern=PAIRING_CODE.pattern),
                             body: dict = Body(...)):
        frame = body.get("frame")
        if not isinstance(frame, str) or not frame.startswith("CF1\t") or "\0" in frame:
            raise Problem(422, "INVALID_MIRROR_FRAME", "The MT5 mirror frame is invalid.")
        try:
            connected = mirrors.publish(x_mirror_code, request.state.session.csrf, frame.encode("utf-8", errors="replace"))
        except PermissionError as exc:
            raise Problem(403, "MIRROR_DENIED", "This mirror is owned by another browser session.") from exc
        except OverflowError as exc:
            raise Problem(429, "MIRROR_LIMIT", "Too many charts are mirroring to MT5.") from exc
        return {"connected": connected, "port": config.port}

    @app.delete("/api/v1/mt5-mirror", status_code=204)
    async def stop_mirror(request: Request, x_mirror_code: str = Header(pattern=PAIRING_CODE.pattern)):
        mirrors.revoke(x_mirror_code, request.state.session.csrf)
        return Response(status_code=204)

    @app.get("/api/v1/mt5-mirror/feed")
    async def mirror_feed(request: Request):
        feed = mirrors.read(request.headers.get("x-mirror-code", ""))
        if feed is None:
            return Response(status_code=404)
        etag = f'"{feed.version}"'
        headers = {"ETag": etag}
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        return Response(feed.version.encode("ascii") + b"\n" + feed.frame, media_type="text/plain", headers=headers)

    @app.get("/api/v1/snapshots")
    async def snapshots():
        return await call("research", "list_snapshots")

    @app.post("/api/v1/snapshots", status_code=201)
    async def create_snapshot(body: dict):
        return await call("research", "create_snapshot", body)

    @app.get("/api/v1/snapshots/{id}")
    async def snapshot(id: str, data: bool = False):
        return await call("research", "get_snapshot", id, data)

    @app.get("/api/v1/backtests")
    async def backtests():
        return await call("research", "list_backtests")

    @app.post("/api/v1/backtests", status_code=202)
    async def create_backtest(body: dict):
        return await call("research", "create_backtest", body)

    @app.get("/api/v1/backtests/{id}")
    async def backtest(id: str):
        return await call("research", "get_backtest", id)

    @app.post("/api/v1/backtests/{id}/cancel")
    async def cancel(id: str):
        return await call("research", "cancel_backtest", id)

    @app.get("/api/v1/backtests/{id}/trades")
    async def report_trades(id: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
        return await call("research", "trades", id, offset, limit)

    @app.get("/api/v1/backtests/{id}/export")
    async def export(id: str, format: str = Query("json", pattern="^(json|csv)$")):
        content = await call("research", "export", id, format)
        return Response(content, media_type="text/csv" if format == "csv" else "application/json",
                        headers={"Content-Disposition": f'attachment; filename="chartfinance-backtest.{format}"'})

    @app.get("/api/v1/sweeps")
    async def sweeps():
        return await call("research", "list_sweeps")

    @app.post("/api/v1/sweeps", status_code=202)
    async def create_sweep(body: dict):
        return await call("research", "create_sweep", body)

    @app.get("/api/v1/sweeps/{id}")
    async def sweep(id: str):
        return await call("research", "get_sweep", id)

    @app.post("/api/v1/sweeps/{id}/cancel")
    async def cancel_sweep(id: str):
        return await call("research", "cancel_sweep", id)

    @app.post("/api/v1/trade/mode")
    async def mode(body: dict):
        return await call("trading", "set_mode", body)

    @app.post("/api/v1/trade/previews")
    async def trade_preview(body: dict):
        return await call("trading", "preview", body)

    @app.post("/api/v1/trade/intents", status_code=202)
    async def submit(body: dict, idempotency_key: str = Header(min_length=8, max_length=128)):
        return await call("trading", "submit", body, idempotency_key)

    @app.get("/api/v1/trade/intents")
    async def intents(limit: int = Query(100, ge=1, le=500)):
        return await call("trading", "intents", limit)

    @app.get("/api/v1/trade/intents/{id}")
    async def get_intent(id: str):
        return await call("trading", "intent", id)

    @app.get("/api/v1/trade/positions")
    async def positions():
        return await call("trading", "positions")

    @app.get("/api/v1/trade/chart-orders")
    async def chart_orders():
        return await call("trading", "chart_orders")

    @app.post("/api/v1/trade/disarm")
    async def disarm():
        return await call("trading", "disarm")

    @app.get("/api/v1/deployments")
    async def deployments():
        return await call("trading", "deployments")

    @app.post("/api/v1/deployments", status_code=201)
    async def deploy(body: dict):
        return await call("trading", "deploy", body)

    @app.post("/api/v1/deployments/{id}/arm")
    async def arm(id: str, body: dict):
        return await call("trading", "arm", id, body)

    @app.post("/api/v1/deployments/{id}/disarm")
    async def disarm_strategy(id: str):
        return await call("trading", "disarm_deployment", id)

    @app.get("/api/v1/signals")
    async def signals(limit: int = Query(100, ge=1, le=500)):
        return await call("trading", "signals", limit)

    if WEB.is_dir():
        async def workspace_page():
            return FileResponse(WEB / "index.html", media_type="text/html")

        for page in ("analysis", "editor", "backtests", "signals", "orders", "replay"):
            app.add_api_route(f"/{page}", workspace_page, methods=["GET", "HEAD"], include_in_schema=False)
        app.mount("/", StaticFiles(directory=WEB, html=True), name="ui")
    else:
        @app.get("/")
        async def missing_build():
            return Response("Build the frontend with scripts/setup.ps1, or run scripts/dev.ps1.", media_type="text/plain", status_code=503)
    return app
