import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from chartfinance.api import create_app
from chartfinance.config import Config
from chartfinance.market_brief import GATEWAY_BASE, GATEWAY_TIMEOUT, GATEWAY_URL, MODELS, complete
from chartfinance.session import issue_ticket


ORIGIN = "http://127.0.0.1:8765"
ROUTE = "/api/v1/market-brief"


def chart_request(client, home, language="English"):
    session = client.post("/api/v1/session", json={"ticket": issue_ticket(home)}, headers={"Origin": ORIGIN})
    headers = {"Origin": ORIGIN, "X-CSRF-Token": session.json()["csrf"]}
    page = client.get("/api/v1/bars?symbol=EURUSD&timeframe=H1").json()
    candle = next(row for row in reversed(page["bars"]) if row["is_closed"])
    return headers, {"symbol": "EURUSD", "timeframe": "H1", "bar_time": candle["time"],
                     "bar_revision": candle["revision"], "connection_key": page["connection_key"],
                     "report_language": language}


def stub_gateway(monkeypatch, outcomes):
    calls = []
    outcomes = iter(outcomes)
    async_client = httpx.AsyncClient

    async def transport(request):
        assert (request.method, str(request.url)) == ("POST", GATEWAY_URL)
        assert request.headers["Authorization"] == "Bearer mock-gateway-key"
        assert request.headers["Content-Type"] == "application/json"
        calls.append(json.loads(request.content))
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        status, content, finish = outcome
        return httpx.Response(status, json={"model": "gateway/evaluated-model", "choices": [
            {"finish_reason": finish, "message": {"content": content}},
        ]})

    def client(*, trust_env, timeout):
        assert not trust_env and timeout == GATEWAY_TIMEOUT
        return async_client(transport=httpx.MockTransport(transport))

    monkeypatch.setattr("chartfinance.market_brief.httpx.AsyncClient", client)
    return calls


@pytest.mark.parametrize("failure", [
    (429, None, "stop"), (503, None, "stop"), TimeoutError(), (200, "", "length"),
    (200, '{"evidence_ids":["closed_price","made_up"]}', "stop"),
    (200, '{"evidence_ids":["closed_price","closed_price"]}', "stop"),
])
def test_brief_retries_same_snapshot_and_renders_only_approved_evidence(tmp_path, monkeypatch, failure):
    calls = stub_gateway(monkeypatch, [failure, (200, '```json\n{"evidence_ids":["tick_volume","closed_price"]}\n```', "stop")])
    with TestClient(create_app(Config(tmp_path, llm_api_key="mock-gateway-key")), base_url=ORIGIN) as client:
        headers, body = chart_request(client, tmp_path, "Persian")
        rejected = client.post(ROUTE, json=body, headers={"Origin": ORIGIN})
        assert rejected.status_code == 403
        response = client.post(ROUTE, json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert [call["model"] for call in calls] == list(MODELS)
    assert calls[0]["messages"] == calls[1]["messages"]
    contents = calls[0]["messages"]
    assert [message["role"] for message in contents] == ["system", "user"]
    snapshot = json.loads(contents[1]["content"])
    assert snapshot["instrument"] == body["symbol"]
    assert snapshot["latest_closed_bar_time"] == body["bar_time"]
    assert snapshot["report_language"] == "Persian"
    assert {"connection_key", "account", "positions", "attachments"}.isdisjoint(snapshot)
    report = response.json()
    sentences = {item["id"]: item["text"] for item in snapshot["evidence"]}
    assert report["sections"] == {
        "market_state": snapshot["market_state"]["text"], "what_to_watch": snapshot["what_to_watch"]["text"],
        "evidence": f'{sentences["tick_volume"]} {sentences["closed_price"]}',
    }
    assert report["source"] == "fixture"
    assert report["as_of_utc"] == snapshot["as_of_utc"]
    assert report["requested_model"] == MODELS[1]
    assert report["returned_model"] == "gateway/evaluated-model"
    assert report["duration_ms"] >= 0


@pytest.mark.parametrize(("outcomes", "status", "code"), [
    ([(401, "private gateway diagnostics", "stop")], 502, "BRIEF_GATEWAY_AUTH"),
    ([(400, "private gateway diagnostics", "stop")], 502, "BRIEF_GATEWAY_REQUEST"),
    ([(503, None, "stop"), (200, "", "stop")], 503, "BRIEF_UNAVAILABLE"),
])
def test_gateway_errors_are_actionable_and_redacted(tmp_path, monkeypatch, outcomes, status, code):
    calls = stub_gateway(monkeypatch, outcomes)
    with TestClient(create_app(Config(tmp_path, llm_api_key="mock-gateway-key")), base_url=ORIGIN) as client:
        headers, body = chart_request(client, tmp_path)
        response = client.post(ROUTE, json=body, headers=headers)
    assert (response.status_code, response.json()["code"]) == (status, code)
    assert "private gateway diagnostics" not in response.text
    assert len(calls) == len(outcomes)


def test_manual_model_rate_limit_does_not_call_fallback(tmp_path, monkeypatch):
    chosen = "openrouter/google/gemma-4-31b-it:free"
    calls = stub_gateway(monkeypatch, [(429, None, "stop")])
    with TestClient(create_app(Config(tmp_path, llm_api_key="mock-gateway-key")), base_url=ORIGIN) as client:
        headers, body = chart_request(client, tmp_path)
        invalid = client.post(ROUTE, json={**body, "model": "invalid model"}, headers=headers)
        assert invalid.status_code == 422
        response = client.post(ROUTE, json={**body, "model": chosen}, headers=headers)
    assert response.status_code == 503
    assert f"{chosen} was rate-limited (HTTP 429)" in response.json()["message"]
    assert [call["model"] for call in calls] == [chosen]


def test_model_catalog_proxies_only_model_ids(tmp_path, monkeypatch):
    async_client = httpx.AsyncClient

    async def gateway(request):
        assert (request.method, str(request.url)) == ("GET", GATEWAY_BASE + "/models")
        assert request.headers["Authorization"] == "Bearer mock-gateway-key"
        return httpx.Response(200, json={"data": [
            {"id": "ollama/z", "metadata": "private"}, {"id": "openrouter/google/gemma-4-31b-it:free",
                "owned_by": "openrouter", "context_length": 128000,
                "capabilities": {"vision": True, "tools": True, "maxOutput": 64000, "search": False}},
            {"id": "ollama/z"}, {"id": "invalid id"}, {"id": 7},
        ]})

    monkeypatch.setattr("chartfinance.market_brief.httpx.AsyncClient",
                        lambda **_: async_client(transport=httpx.MockTransport(gateway)))
    with TestClient(create_app(Config(tmp_path, llm_api_key="mock-gateway-key")), base_url=ORIGIN) as client:
        assert client.get(f"{ROUTE}/models").status_code == 401
        chart_request(client, tmp_path)
        monitor = client.app.state.services["market_brief"]
        monitor.observe("openrouter/google/gemma-4-31b-it:free", "rate_limited")
        monitor.observe("openrouter/google/gemma-4-31b-it:free", "responded")
        catalog = client.get(f"{ROUTE}/models").json()
        assert catalog["models"] == ["ollama/z", "openrouter/google/gemma-4-31b-it:free"]
        assert catalog["details"][0]["availability"] == "untested"
        assert catalog["details"][1] == {
            "id": "openrouter/google/gemma-4-31b-it:free", "provider": "openrouter",
            "capabilities": ["vision", "tools"], "context_tokens": 128000, "output_tokens": 64000,
            "availability": "responded", "free_label": True, "rate_limited_recently": True,
            "observed_at_utc": catalog["details"][1]["observed_at_utc"],
        }
        assert catalog["details"][1]["observed_at_utc"]
        assert "private" not in str(catalog)


def test_frozen_analysis_shares_reference_levels_and_keeps_raw_bars_local(tmp_path, monkeypatch):
    calls = stub_gateway(monkeypatch, [(429, None, "stop")])
    with TestClient(create_app(Config(tmp_path, llm_api_key="mock-gateway-key")), base_url=ORIGIN) as client:
        headers, body = chart_request(client, tmp_path)
        response = client.post(ROUTE, json={**body, "model": "ollama/test", "include_chart": True}, headers=headers)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["requested_model"] is None and "HTTP 429" in report["model_error"]
    assert report["sections"]["market_state"] and report["sections"]["what_to_watch"]
    bars = report["chart"]["bars"]
    assert len(bars) == 120 and bars[-1]["time"] == body["bar_time"]
    annotations = {item["id"]: item for item in report["chart"]["annotations"]}
    assert annotations["close"]["price"] == bars[-1]["close"]
    assert annotations["upper"]["price"] == max(bar["high"] for bar in bars[-21:-1])
    assert annotations["lower"]["price"] == min(bar["low"] for bar in bars[-21:-1])
    snapshot = json.loads(calls[0]["messages"][1]["content"])
    assert {"_chart", "chart", "bars"}.isdisjoint(snapshot)
    assert snapshot["what_to_watch"]["range_high"] == annotations["upper"]["price"]


def test_chart_analysis_works_with_gateway_configured_but_never_calls_it(tmp_path, monkeypatch):
    calls = stub_gateway(monkeypatch, [])
    route = "/api/v1/chart-analysis"
    with TestClient(create_app(Config(tmp_path, llm_api_key="mock-gateway-key")), base_url=ORIGIN) as client:
        assert client.post(route, json={}, headers={"Origin": ORIGIN}).status_code == 401
        headers, body = chart_request(client, tmp_path, "Persian")
        assert client.post(route, json={**body, "model": "ollama/test"}, headers=headers).status_code == 422
        response = client.post(route, json=body, headers=headers)
        assert client.post(route, json={**body, "bar_revision": body["bar_revision"] + 1},
                           headers=headers).status_code == 409
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["report_language"] == "Persian" and report["source"] == "fixture"
    assert report["chart"]["bars"][-1]["time"] == body["bar_time"]
    assert len(report["chart"]["annotations"]) == 3
    assert all(report["sections"].values())
    assert {"requested_model", "returned_model", "model_error"}.isdisjoint(report)
    assert not calls


def test_missing_key_or_revised_chart_never_calls_gateway(tmp_path, monkeypatch, caplog):
    calls = stub_gateway(monkeypatch, [])
    for api_key in ("", "mock-gateway-key"):
        with TestClient(create_app(Config(tmp_path, llm_api_key=api_key)), base_url=ORIGIN) as client:
            assert client.get("/api/health").json()["market_brief_configured"] is bool(api_key)
            headers, body = chart_request(client, tmp_path)
            response = client.post(ROUTE, json={**body, "bar_revision": body["bar_revision"] + 1}, headers=headers)
            assert response.status_code == (409 if api_key else 503)
            problem = response.json()
            assert f"code={problem['code']} request={problem['correlation_id']}" in caplog.text
            assert client.post(ROUTE, json={**body, "bar_time": True}, headers=headers).status_code == 422
    assert not calls
    assert "mock-gateway-key" not in caplog.text


def test_primary_gateway_success(monkeypatch):
    calls = stub_gateway(monkeypatch, [(200, '{"evidence_ids":["closed_price","tick_volume"]}', "stop")])
    async def request():
        async with httpx.AsyncClient(trust_env=False, timeout=GATEWAY_TIMEOUT) as client:
            return await complete(client, "mock-gateway-key", MODELS[0], {"report_language": "English"})

    content, model = asyncio.run(request())
    assert json.loads(content)["evidence_ids"] == ["closed_price", "tick_volume"]
    assert model == "gateway/evaluated-model"
    assert [call["model"] for call in calls] == [MODELS[0]]


def test_gateway_attempt_times_out_even_while_streaming(monkeypatch):
    from chartfinance.market_brief import GatewayError

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"choices":'
            await asyncio.sleep(10)

    async def request():
        def gateway(_request):
            return httpx.Response(200, stream=SlowStream())

        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway)) as client:
            return await complete(client, "mock-gateway-key", MODELS[0], {"report_language": "English"})

    monkeypatch.setattr("chartfinance.market_brief.GATEWAY_TIMEOUT", 0.05)
    with pytest.raises(GatewayError, match="timeout"):
        asyncio.run(request())
