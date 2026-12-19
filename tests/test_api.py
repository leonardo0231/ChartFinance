from contextlib import closing
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from chartfinance.api import create_app
from chartfinance.config import Config
from chartfinance.session import issue_ticket
from chartfinance.storage import backup, connect, migrate, read_workspace, write_workspace

ORIGIN = "http://127.0.0.1:8765"


def test_local_browser_session_and_persistent_workspace(tmp_path):
    with TestClient(create_app(Config(tmp_path)), base_url=ORIGIN) as client:
        assert client.get("/api/v1/status").status_code == 401
        assert client.get("/api/health", headers={"Host": "other.test"}).status_code == 403
        assert client.get("/api/v1/symbols", headers={"Origin": "http://other.test"}).status_code == 403
        ticket = issue_ticket(tmp_path)
        assert client.post("/api/v1/session", json={"ticket": ticket}).status_code == 403
        session = client.post("/api/v1/session", json={"ticket": ticket}, headers={"Origin": ORIGIN})
        assert session.status_code == 200
        cookie = session.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        assert client.post("/api/v1/session", json={"ticket": ticket}, headers={"Origin": ORIGIN}).status_code == 401

        headers = {"Origin": ORIGIN, "X-CSRF-Token": session.json()["csrf"]}
        assert client.get("/api/v1/status").json()["trading"]["mode"] == "Research"
        assert len(client.get("/api/v1/scripts").json()) >= 5
        assert client.post("/api/v1/trade/previews", json={}, headers={"Origin": ORIGIN}).status_code == 403
        assert client.post("/api/v1/trade/previews", json={}, headers=headers).status_code >= 400
        assert client.post("/api/v1/previews", json={}, headers={**headers, "Origin": "http://other.test"}).status_code == 403
        draft = {"revision": 0, "document": {"layout": 2}}
        assert client.put("/api/v1/workspace", json=draft, headers=headers).json()["revision"] == 1
        assert client.put("/api/v1/workspace", json=draft, headers=headers).status_code == 409
        assert client.get("/api/v1/workspace").json()["document"] == {"layout": 2}

        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(ORIGIN.replace("http:", "ws:") + "/api/v1/stream", headers={"Origin": "http://other.test"}):
                pass
        with client.websocket_connect(ORIGIN.replace("http:", "ws:") + "/api/v1/stream", headers={"Origin": ORIGIN}) as ws:
            ws.send_json({"type": "subscribe", "symbol": "EURUSD", "timeframe": "M1"})
            envelope = ws.receive_json()
            assert envelope["type"] == "snapshot"
            assert envelope["payload"]["bars"] and envelope["payload"]["symbol"] == "EURUSD"
            assert all(bar["time"] % 60 == 0 for bar in envelope["payload"]["bars"])
    assert read_workspace(Config(tmp_path).db)["revision"] == 1


def test_backup_and_restore_isolated_from_existing_workspace(tmp_path: Path):
    current = tmp_path / "working" / "workspace.sqlite3"
    copy = tmp_path / "backup.sqlite3"
    restored = tmp_path / "restored" / "workspace.sqlite3"
    migrate(current)
    write_workspace(current, 0, {"layout": 4})
    with closing(connect(current)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        backup(current, copy)
    write_workspace(current, 1, {"layout": 1})
    backup(copy, restored)
    migrate(restored)
    assert read_workspace(restored) == {"revision": 1, "document": {"layout": 4}}
    with pytest.raises(FileExistsError):
        backup(restored, current)
    assert read_workspace(current) == {"revision": 2, "document": {"layout": 1}}



def test_mt5_mirror_is_read_only_and_expires(tmp_path, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("chartfinance.mirror.monotonic", lambda: clock[0])
    app = create_app(Config(tmp_path))
    path = "/api/v1/mt5-mirror"
    frame = {"frame": "CF1\tEURUSD\tH1\t1\nO\tp0L\t0\tL\t10\t1.12\t20\t1.15\t128\t1\t0\t"}
    key = {"X-Mirror-Code": uuid4().hex}
    with TestClient(app, base_url=ORIGIN) as browser:
        terminal = TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 12345))
        assert terminal.get(path + "/feed", headers=key).status_code == 404
        assert terminal.put(path, headers={**key, "Origin": ORIGIN}, json=frame).status_code == 401
        session = browser.post("/api/v1/session", json={"ticket": issue_ticket(tmp_path)}, headers={"Origin": ORIGIN})
        write = {**key, "Origin": ORIGIN, "X-CSRF-Token": session.json()["csrf"]}
        assert browser.put(path, headers={**key, "Origin": ORIGIN}, json=frame).status_code == 403
        assert browser.put(path, headers=write, json=frame).json() == {"connected": False, "port": 8765}
        assert terminal.get(path + "/feed").status_code == 404
        assert terminal.get(path + "/feed", headers={**key, "Origin": "http://invalid.test"}).status_code == 403
        native = {**key, "Host": "127.0.0.1"}
        assert terminal.get("/api/health", headers=native).status_code == 403
        assert terminal.get(path + "/feed", headers={**native, "Origin": ORIGIN}).status_code == 403
        assert terminal.get(path + "/feed", headers={**key, "Host": "untrusted.test"}).status_code == 403
        update = terminal.get(path + "/feed", headers=native)
        assert update.status_code == 200
        assert update.text.split("\n", 1)[1] == frame["frame"]
        received = {**key, "If-None-Match": update.headers["etag"]}
        assert terminal.get(path + "/feed", headers=received).status_code == 304
        assert browser.put(path, headers=write, json=frame).json()["connected"]
        modified = {"frame": frame["frame"].replace("1.15", "1.16")}
        assert browser.put(path, headers=write, json=modified).status_code == 200
        assert terminal.get(path + "/feed", headers=received).text.endswith(modified["frame"])
        assert terminal.delete(path, headers={**key, "Origin": ORIGIN}).status_code == 401
        assert browser.delete(path, headers=write).status_code == 204
        assert terminal.get(path + "/feed", headers=key).status_code == 404
        assert browser.put(path, headers=write, json=frame).status_code == 200
        clock[0] += 76
        assert terminal.get(path + "/feed", headers=key).status_code == 404


def test_empty_launcher_environment_uses_defaults(monkeypatch):
    for name in ("CF_SOURCE", "CF_PORT", "CF_MT5_EXE"):
        monkeypatch.setenv(name, "")
    config = Config.from_env()
    assert config.source == "fixture"
    assert config.port == 8765
    assert config.terminal is None

