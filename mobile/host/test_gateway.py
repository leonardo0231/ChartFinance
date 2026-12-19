import socket
import threading
import time

import pytest
import uvicorn
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from chartfinance.api import create_app
from chartfinance.config import Config
from chartfinance.session import COOKIE, issue_ticket
from mobile.host.gateway import create_gateway


@pytest.fixture
def host(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>Workspace</html>", encoding="utf-8")
    (dist / "assets" / "pine-worker-test.js").write_text("// Worker", encoding="utf-8")
    home = tmp_path / "backend"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(
            create_app(Config(home=home, source="fixture", port=port)),
            access_log=False,
            log_level="warning",
            lifespan="on",
        ))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and worker.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            yield home, port, dist
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive()


def test_workspace_pairing_isolation_and_stream(host):
    home, port, dist = host
    origin = "https://charts.example.com"
    app = create_gateway(origin, port, dist)
    with TestClient(app, base_url=origin) as client:
        assert client.get("/mobile/health").json() == {"service": "chartfinance-mobile", "version": 1}
        for path in ("/", "/analysis", "/backtests", "/signals", "/orders", "/replay", "/editor"):
            page = client.get(path)
            assert page.text == "<html>Workspace</html>"
            assert "wss://charts.example.com" in page.headers["content-security-policy"]
            assert page.headers["cache-control"] == "no-store"
        assert "unsafe-eval" in client.get("/assets/pine-worker-test.js").headers["content-security-policy"]
        assert client.get("/api/v1/status", headers={"Host": "attacker.example"}).status_code == 403
        assert client.get("/api/v1/status", headers={"X-Forwarded-Host": "127.0.0.1"}).status_code == 401

        ticket = {"ticket": issue_ticket(home)}
        auth_path = "/api/v1/session"
        assert client.post(auth_path, json=ticket).status_code == 403
        assert client.post(auth_path, json=ticket, headers={"Origin": "https://other.example.com"}).status_code == 403
        signed_in = client.post(auth_path, json=ticket, headers={"Origin": origin})
        assert signed_in.status_code == 200
        for flag in ("HttpOnly", "SameSite=strict", "Secure"):
            assert flag in signed_in.headers["set-cookie"]
        assert client.post(auth_path, json=ticket, headers={"Origin": origin}).status_code == 401
        assert client.get("/api/v1/status").json()["source"] == "fixture"

        session = client.cookies.get(COOKIE)
        client.cookies.clear()
        assert client.get("/api/v1/status").status_code == 401
        assert client.get("/api/v1/status", headers={"Authorization": f"Bearer {session}"}).status_code == 401
        client.cookies.set(COOKIE, session)

        for path in ("/api/v1/market-brief", "/api/v1/market-brief/models", "/api/v1/market-brief%2Fmodels",
                     "/api/v1/mt5-mirror/feed"):
            assert client.get(path).status_code == 404
        assert client.post("/api/v1/market-brief", headers={"Origin": origin}, json={}).status_code == 404

        stream = "wss://charts.example.com/api/v1/stream"
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(stream, headers={"Origin": "https://other.example.com"}):
                pass
        with client.websocket_connect(stream, headers={"Origin": origin}) as ws:
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "pong"}
            ws.send_json({"type": "subscribe", "symbol": "EURUSD", "timeframe": "M15"})
            packet = ws.receive_json()
            assert packet["type"] == "snapshot"
            assert packet["payload"]["symbol"] == "EURUSD"
            assert packet["payload"]["bars"]


def test_paper_order_preserves_csrf_and_idempotency(host):
    home, port, dist = host
    origin = "http://127.0.0.1:8767"
    with TestClient(create_gateway(origin, port, dist), base_url=origin) as client:
        headers = {"Origin": origin}
        signed_in = client.post("/api/v1/session", json={"ticket": issue_ticket(home)}, headers=headers)
        assert signed_in.status_code == 200
        assert "Secure" not in signed_in.headers["set-cookie"]
        mode = "/api/v1/trade/mode"
        assert client.post(mode, json={"mode": "Paper"}, headers=headers).status_code == 403
        headers["X-CSRF-Token"] = signed_in.json()["csrf"]
        assert client.post(mode, json={"mode": "Paper"}, headers=headers).status_code == 200
        review = client.post("/api/v1/trade/previews", headers=headers,
                             json={"symbol": "EURUSD", "side": "buy", "lots": .01})
        assert review.status_code == 200
        payload = {"preview_id": review.json()["id"]}
        intents = "/api/v1/trade/intents"
        intent_headers = {**headers, "Idempotency-Key": "mobile-paper-test"}
        sent = client.post(intents, headers=intent_headers, json=payload)
        assert sent.status_code == 202
        replayed = client.post(intents, headers=intent_headers, json=payload)
        assert replayed.json()["id"] == sent.json()["id"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = client.get(f"{intents}/{sent.json()['id']}").json()
            if result["status"] == "FILLED":
                break
            time.sleep(.05)
        assert result["status"] == "FILLED"
        assert len(client.get("/api/v1/trade/positions").json()) == 1
        assert client.post("/api/v1/trade/disarm", headers=headers).json()["mode"] == "Research"
