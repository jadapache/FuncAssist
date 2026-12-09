"""The MCP endpoint: protocol, host and origin checks, limits, alerts and what a tool call returns."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ai.tools import registry as reg
from app.api import mcp_endpoint as ep
from app.core import mcp_limits as lim
from app.core import mcp_oauth
from app.core.mcp_access import Principal

HOST = "fa.example.org"
CONFIG = mcp_oauth.OAuthConfig("https://idp.example.org", "https://idp.example.org/jwks", f"https://{HOST}/mcp")
PRINCIPAL = Principal("u1", "c1", "claude-app", frozenset({"knowledge:read", "documents:read"}), "internal", ("https://claude.ai",))


@pytest.fixture
def env(monkeypatch):
  events = []
  monkeypatch.setattr(ep, "log_security_event", lambda kind, **f: events.append((kind, f)))
  monkeypatch.setattr(ep.mcp_oauth, "load_config", lambda settings: CONFIG)
  monkeypatch.setattr(lim, "user_calls", lim.SlidingWindow(100))
  monkeypatch.setattr(lim, "client_calls", lim.SlidingWindow(100))
  monkeypatch.setattr(lim, "user_concurrency", lim.ConcurrencyGate(2))
  monkeypatch.setattr(lim, "denials", lim.DenialAlerts(3, 100))
  principal = {"value": PRINCIPAL}
  app = FastAPI()
  app.include_router(ep.router)
  app.dependency_overrides[ep.get_mcp_principal] = lambda: principal["value"]
  client = TestClient(app, base_url=f"https://{HOST}")
  return SimpleNamespace(client=client, events=events, principal=principal)


def rpc(env, method, params=None, id=1, **kw):
  body = {"jsonrpc": "2.0", "method": method}
  if id is not None:
    body["id"] = id
  if params is not None:
    body["params"] = params
  return env.client.post("/mcp", json=body, **kw)


def test_initialize_negotiates_the_version(env):
  res = rpc(env, "initialize", {"protocolVersion": "2025-03-26"}).json()
  assert res["id"] == 1 and res["result"]["protocolVersion"] == "2025-03-26"
  assert res["result"]["capabilities"] == {"tools": {"listChanged": False}}
  assert res["result"]["serverInfo"]["name"] == "funcassist"
  assert rpc(env, "initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"] == ep.PROTOCOL_VERSIONS[0]
  assert rpc(env, "initialize").json()["result"]["protocolVersion"] == ep.PROTOCOL_VERSIONS[0]


def test_notifications_get_no_answer_and_ping_works(env):
  res = rpc(env, "notifications/initialized", id=None)
  assert res.status_code == 202 and res.content == b""
  assert rpc(env, "ping").json()["result"] == {}


def test_tools_list_follows_scopes_and_ceiling(env):
  names = {t["name"] for t in rpc(env, "tools/list").json()["result"]["tools"]}
  assert names == {"search_knowledge", "read_document"}
  env.principal["value"] = Principal("u1", "c1", "x", frozenset({"knowledge:read"}), "internal")
  assert {t["name"] for t in rpc(env, "tools/list").json()["result"]["tools"]} == {"search_knowledge"}
  env.principal["value"] = Principal("u1", "c1", "x", frozenset({"knowledge:read"}), "public")
  assert rpc(env, "tools/list").json()["result"]["tools"] == []


def test_tools_call_returns_protected_content(env, monkeypatch):
  seen = {}

  async def fake_assemble(query, sources, user_id, project_id=None):
    seen.update(query=query, sources=sources, user_id=user_id)
    return SimpleNamespace(is_empty=False, chunks=[SimpleNamespace(id="c", source_label="Wiki", text="Escribir a ana@example.org")])
  monkeypatch.setattr(reg, "assemble_context", fake_assemble)
  res = rpc(env, "tools/call", {"name": "search_knowledge", "arguments": {"query": "q"}}).json()["result"]
  text = res["content"][0]["text"]
  assert res["isError"] is False and "[EMAIL]" in text and "ana@example.org" not in text
  assert text.startswith("<<<DATOS_EXTERNOS id=")
  assert seen == {"query": "q", "sources": ["knowledge"], "user_id": "u1"}  # the user comes from the token, never the arguments


def test_tools_call_errors(env):
  assert rpc(env, "tools/call", {"arguments": {}}).json()["error"]["code"] == ep.INVALID_PARAMS
  hidden = rpc(env, "tools/call", {"name": "create_artifact", "arguments": {"content": "x"}}).json()["result"]
  assert hidden["isError"] is True and "no disponible" in hidden["content"][0]["text"]
  bad = rpc(env, "tools/call", {"name": "search_knowledge", "arguments": {"query": "q", "evil": 1}}).json()["result"]
  assert bad["isError"] is True and "campos no permitidos" in bad["content"][0]["text"]


def test_unknown_methods_and_malformed_messages(env):
  assert rpc(env, "resources/list").json()["error"]["code"] == ep.METHOD_NOT_FOUND
  assert env.client.post("/mcp", content=b"{nope", headers={"content-type": "application/json"}).status_code == 400
  batch = env.client.post("/mcp", json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
  assert batch.status_code == 400 and batch.json()["error"]["code"] == ep.INVALID_REQUEST
  assert env.client.post("/mcp", json={"id": 1, "method": "ping"}).status_code == 400


def test_large_bodies_are_refused(env):
  big = {"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"pad": "x" * (lim.MAX_BODY_BYTES + 10)}}
  assert env.client.post("/mcp", json=big).status_code == 413
  # a client that lies about the length is caught by the real size
  res = env.client.post("/mcp", content=b"x" * (lim.MAX_BODY_BYTES + 1), headers={"content-length": "10"})
  assert res.status_code in (413, 400)


def test_the_host_must_be_the_endpoints_own(env):
  assert rpc(env, "ping", headers={"host": "evil.example.com"}).status_code == 403
  assert rpc(env, "ping", headers={"host": HOST.upper()}).status_code == 200
  assert ("mcp_request", {"decision": "denied", "reason": "host_not_allowed"}) in env.events
  assert env.client.get("/mcp", headers={"host": "evil.example.com"}).status_code == 403


def test_a_browser_origin_must_be_approved_for_the_client(env):
  assert rpc(env, "ping", headers={"origin": "https://claude.ai"}).status_code == 200
  assert rpc(env, "ping", headers={"origin": "https://claude.ai/"}).status_code == 200
  assert rpc(env, "ping").status_code == 200  # no Origin: not a browser
  res = rpc(env, "ping", headers={"origin": "https://evil.example.com"})
  assert res.status_code == 403 and "evil" not in res.text
  assert env.events[-1][1]["reason"] == "origin_not_allowed"


def test_rate_limits_answer_429(env, monkeypatch):
  monkeypatch.setattr(lim, "user_calls", lim.SlidingWindow(2))
  assert [rpc(env, "ping").status_code for _ in range(3)] == [200, 200, 429]
  assert any(f.get("reason") == "user_rate_limit" for _, f in env.events)
  monkeypatch.setattr(lim, "client_calls", lim.SlidingWindow(1))
  monkeypatch.setattr(lim, "user_calls", lim.SlidingWindow(100))
  assert [rpc(env, "ping").status_code for _ in range(2)] == [200, 429]
  assert any(f.get("reason") == "client_rate_limit" for _, f in env.events)


def test_too_many_simultaneous_calls_answer_429(env, monkeypatch):
  gate = lim.ConcurrencyGate(1)
  monkeypatch.setattr(lim, "user_concurrency", gate)
  with gate.slot("c1:u1"):
    res = rpc(env, "ping")
  assert res.status_code == 429 and any(f.get("reason") == "concurrency" for _, f in env.events)
  assert rpc(env, "ping").status_code == 200


def test_repeated_denials_raise_one_alert(env):
  for _ in range(4):
    rpc(env, "tools/call", {"name": "create_artifact", "arguments": {}})
  alerts = [f for kind, f in env.events if kind == "mcp_alert"]
  assert len(alerts) == 1 and alerts[0]["reason"] == "not_exposed" and alerts[0]["client"] == "c1"


def test_repeated_bad_origins_raise_an_alert(env):
  for _ in range(3):
    rpc(env, "ping", headers={"origin": "https://evil.example.com"})
  assert [f["reason"] for kind, f in env.events if kind == "mcp_alert"] == ["origin_not_allowed"]


def test_get_is_not_allowed_and_metadata_is_public(env, monkeypatch):
  res = env.client.get("/mcp")
  assert res.status_code == 405 and res.headers["allow"] == "POST"
  meta = env.client.get("/.well-known/oauth-protected-resource").json()
  assert meta["resource"] == CONFIG.audience and meta["authorization_servers"] == [CONFIG.issuer]
  monkeypatch.setattr(ep.mcp_oauth, "load_config", lambda settings: None)
  assert env.client.get("/.well-known/oauth-protected-resource").status_code == 404
  assert rpc(env, "ping", headers={"host": "anything.example.org"}).status_code == 200  # unconfigured: auth answers 404 itself
