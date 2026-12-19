"""Serve the Android workspace beside the loopback ChartFinance service."""

import argparse
import asyncio
import ipaddress
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

DIST = Path(__file__).resolve().parents[1] / "workspace-dist"
PAGES = ("/", "/analysis", "/editor", "/backtests", "/signals", "/orders", "/replay")
API_RESOURCES = frozenset({
    "session", "status", "symbols", "bars", "pine", "ticks", "workspace", "scripts", "previews",
    "mt5-mirror", "snapshots", "backtests", "sweeps", "trade", "deployments", "signals", "chart-analysis",
})
SESSION_COOKIE = "chartfinance_session"
SESSION_VALUE = re.compile(r"[A-Za-z0-9_-]{43}")
PINE_WORKER = re.compile(r"/assets/pine-worker-[\w-]+\.js")
INSTANCE = re.compile(r"[0-9a-f]{24}")
BODY_LIMIT = 1_048_576
REQUEST_HEADERS = ("content-type", "x-csrf-token", "idempotency-key", "x-mirror-code")
RESPONSE_HEADERS = ("cache-control", "content-type", "content-disposition", "etag", "x-correlation-id")


def problem(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"code": code, "message": message}, status_code=status)


def cookie_header(connection: Request | WebSocket) -> dict[str, str]:
    value = connection.cookies.get(SESSION_COOKIE, "")
    return {"cookie": f"{SESSION_COOKIE}={value}"} if SESSION_VALUE.fullmatch(value) else {}


def create_gateway(origin: str, backend_port: int, dist: Path = DIST) -> Starlette:
    public_url = urlsplit(origin)
    secure = public_url.scheme == "https"
    upstream_origin = f"http://127.0.0.1:{backend_port}"
    upstream_url = httpx.URL(upstream_origin)
    upstream_ws = f"ws://127.0.0.1:{backend_port}/api/v1/stream"
    public_ws = ("wss://" if secure else "ws://") + public_url.netloc

    @asynccontextmanager
    async def lifespan(app):
        async with httpx.AsyncClient(trust_env=False, timeout=20, follow_redirects=False) as client:
            app.state.upstream = client
            yield

    async def workspace(_: Request):
        return FileResponse(dist / "index.html", media_type="text/html")

    async def health(request: Request):
        try:
            response = await request.app.state.upstream.send(
                httpx.Request("GET", upstream_url.copy_with(path="/api/health"), extensions={
                    "timeout": {"connect": 2, "read": 2, "write": 2, "pool": 2},
                }),
            )
            info = response.json()
            if (response.is_success and isinstance(info, dict) and info.get("status") == "ok"
                    and INSTANCE.fullmatch(str(info.get("instance", "")))):
                return JSONResponse({"service": "chartfinance-mobile", "version": 1})
        except (httpx.HTTPError, ValueError):
            pass
        return problem(503, "HOST_UNAVAILABLE", "Start the ChartFinance service on the Windows host.")

    async def api(request: Request):
        tail = request.path_params["endpoint"]
        segments = tail.split("/")
        if (segments[0] not in API_RESOURCES or any(part in {"", ".", ".."} for part in segments)
                or tail == "mt5-mirror/feed"
                or (segments[0] == "chart-analysis" and (tail != "chart-analysis" or request.method != "POST"))):
            return problem(404, "ROUTE_NOT_FOUND", "This route is unavailable in the mobile workspace.")

        body = None
        if request.method not in {"GET", "HEAD"}:
            length = request.headers.get("content-length", "0")
            if ("transfer-encoding" in request.headers or not length.isascii() or not length.isdecimal()):
                return problem(400, "BODY_LENGTH", "Use a request with a fixed body length.")
            if len(length) > 7 or int(length) > BODY_LIMIT:
                return problem(413, "BODY_TOO_LARGE", "Request body exceeds 1 MiB.")
            body = await request.body()
            if len(body) != int(length):
                return problem(400, "BODY_LENGTH", "Use a request with a fixed body length.")

        headers = {name: request.headers[name] for name in REQUEST_HEADERS if name in request.headers}
        headers.update(cookie_header(request))
        if request.headers.get("origin"):
            headers["origin"] = upstream_origin
        url = upstream_url.copy_with(path="/api/v1/" + tail, query=request.scope["query_string"] or None)
        options = {"timeout": {"connect": 5, "read": 45, "write": 5, "pool": 5}} if tail == "chart-analysis" else None
        try:
            # A prebuilt Request applies only this caller's cookie, even with a pooled client.
            result = await request.app.state.upstream.send(
                httpx.Request(request.method, url, headers=headers, content=body, extensions=options)
            )
        except httpx.HTTPError:
            return problem(503, "HOST_UNAVAILABLE", "The Windows service is unavailable. Review any pending order before retrying.")
        response_headers = {name: result.headers[name] for name in RESPONSE_HEADERS if name in result.headers}
        response = Response(result.content, status_code=result.status_code, headers=response_headers)
        for value in result.headers.get_list("set-cookie"):
            if tail == "session" and value.startswith(SESSION_COOKIE + "="):
                if secure and not re.search(r"(?:^|;)\s*secure\s*(?:;|$)", value, re.IGNORECASE):
                    value += "; Secure"
                response.headers.append("set-cookie", value)
        return response

    async def stream(websocket: WebSocket):
        headers = cookie_header(websocket)
        if (websocket.headers.getlist("host") != [public_url.netloc]
                or websocket.headers.getlist("origin") != [origin]
                or websocket.url.scheme != ("wss" if secure else "ws")
                or "cookie" not in headers):
            await websocket.close(code=1008)
            return

        try:
            async with connect(upstream_ws, origin=upstream_origin, additional_headers=headers, proxy=None,
                               open_timeout=4, close_timeout=3, max_size=4 * 1024 * 1024) as upstream:
                await websocket.accept()

                async def receive_mobile():
                    while True:
                        packet = await websocket.receive()
                        if packet["type"] == "websocket.disconnect":
                            return None
                        if packet.get("text") is None:
                            return 1003
                        await asyncio.wait_for(upstream.send(packet["text"]), 5)

                async def receive_host():
                    while True:
                        packet = await upstream.recv()
                        if isinstance(packet, bytes):
                            return 1003
                        await asyncio.wait_for(websocket.send_text(packet), 5)

                tasks = {asyncio.create_task(receive_mobile()), asyncio.create_task(receive_host())}
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        code = task.result()
                        if code is not None:
                            await websocket.close(code=code)
                            break
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except InvalidHandshake:
            await websocket.close(code=1008)
        except ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd else 1012
            if code in {1005, 1006, 1015}:
                code = 1012
            await close_stream(websocket, code)
        except (OSError, TimeoutError):
            await close_stream(websocket, 1013)
        except WebSocketDisconnect:
            pass

    async def protect(request: Request, call_next):
        if request.headers.getlist("host") != [public_url.netloc] or request.url.scheme != public_url.scheme:
            return problem(403, "HOST_DENIED", "Use the configured address of this ChartFinance gateway.")
        supplied_origin = request.headers.getlist("origin")
        write = request.method not in {"GET", "HEAD", "OPTIONS"}
        if supplied_origin not in ([], [origin]) or (write and supplied_origin != [origin]):
            return problem(403, "ORIGIN_DENIED", "Use this operation from the Android workspace.")
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if request.url.path.startswith(("/api/", "/mobile/")) or request.url.path in PAGES:
            response.headers["Cache-Control"] = "no-store"
        else:
            response.headers["Cache-Control"] = "public, max-age=86400"
        if PINE_WORKER.fullmatch(request.url.path):
            # PineTS evaluates the bundled indicator sources inside this isolated worker.
            policy = "default-src 'none'; script-src 'self' 'unsafe-eval'; connect-src 'none'"
        else:
            policy = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                f"connect-src 'self' {public_ws}; worker-src 'self' blob:; img-src 'self' data: blob:; "
                "font-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            )
        response.headers["Content-Security-Policy"] = policy
        return response

    return Starlette(
        lifespan=lifespan,
        middleware=[Middleware(BaseHTTPMiddleware, dispatch=protect)],
        routes=[
            Route("/mobile/health", health),
            WebSocketRoute("/api/v1/stream", stream),
            Route("/api/v1/{endpoint:path}", api, methods=["GET", "HEAD", "POST", "PUT", "DELETE"]),
            *[Route(page, workspace) for page in PAGES],
            Mount("/assets", StaticFiles(directory=dist / "assets")),
        ],
    )


async def close_stream(websocket: WebSocket, code: int) -> None:
    try:
        await websocket.close(code=code)
    except (RuntimeError, WebSocketDisconnect):
        pass


def port_number(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Choose a port between 1024 and 65535.") from exc
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("Choose a port between 1024 and 65535.")
    return port


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-port", type=port_number, default=os.environ.get("CF_PORT") or "8765")
    parser.add_argument("--port", type=port_number, default=8767)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--origin", help="Exact Android-facing origin, for example https://charts.example.com:8767")
    parser.add_argument("--cert", type=Path, help="Trusted TLS certificate chain in PEM format")
    parser.add_argument("--key", type=Path, help="TLS private key in PEM format")
    args = parser.parse_args()

    origin = args.origin or f"http://127.0.0.1:{args.port}"
    try:
        address = ipaddress.ip_address(args.bind)
        parsed = urlsplit(origin)
        host = parsed.hostname
        origin_port = parsed.port
    except ValueError as exc:
        parser.error(str(exc))
    if (not host or not re.fullmatch(r"[a-z0-9.\-:\[\]]+", parsed.netloc)
            or parsed.scheme not in {"http", "https"} or origin != f"{parsed.scheme}://{parsed.netloc}"
            or origin_port in {0, 443 if parsed.scheme == "https" else 80}):
        parser.error("Provide an exact HTTP or HTTPS origin with hostname and optional port.")
    if parsed.scheme == "https":
        if not args.cert or not args.key or not args.cert.is_file() or not args.key.is_file():
            parser.error("HTTPS requires both a readable --cert and --key.")
    elif (str(address) != "127.0.0.1" or host != "127.0.0.1"
            or (origin_port or 80) != args.port or args.cert or args.key):
        parser.error("HTTP is available for loopback only. Use an HTTPS origin and certificate for network access.")
    if args.port == args.backend_port:
        parser.error("Choose a gateway port different from the backend port.")
    if not (DIST / "index.html").is_file() or not (DIST / "assets").is_dir():
        parser.error("Build the workspace bundle in mobile/workspace-dist before starting the gateway.")

    uvicorn.run(create_gateway(origin, args.backend_port), host=args.bind, port=args.port,
                ssl_certfile=args.cert, ssl_keyfile=args.key, proxy_headers=False,
                access_log=False, ws_max_size=32_768, ws_max_queue=16)


if __name__ == "__main__":
    main()
