"""Administrators approve external MCP clients and set their ceiling; users revoke their own connections."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.api import mcp_clients as mod
from app.api.deps import get_current_admin_user, get_current_user, get_mcp_access_repository
from app.core import mcp_oauth

ADMIN = {"id": "admin-1", "role": "admin"}
USER = {"id": "u1", "role": "user"}


class FakeRepo:
  def __init__(self):
    self.clients: dict[str, dict] = {}
    self.grants: dict[tuple, dict] = {}

  async def create_client(self, name, oauth_client_id, allowed_scopes, allowed_origins, classification_ceiling, created_by):
    if any(c["name"] == name or c["oauth_client_id"] == oauth_client_id for c in self.clients.values()):
      raise IntegrityError("insert", {}, Exception("duplicate"))
    cid = f"c{len(self.clients) + 1}"
    self.clients[cid] = {"id": cid, "name": name, "oauth_client_id": oauth_client_id, "status": "approved",
                         "allowed_scopes": allowed_scopes, "allowed_origins": allowed_origins,
                         "classification_ceiling": classification_ceiling, "created_by": created_by}
    return self.clients[cid]

  async def list_clients(self):
    return list(self.clients.values())

  async def update_client(self, cid, updates):
    if cid not in self.clients:
      return None
    if updates.get("name") == "taken":
      raise IntegrityError("update", {}, Exception("duplicate"))
    self.clients[cid].update(updates)
    return self.clients[cid]

  async def delete_client(self, cid):
    return self.clients.pop(cid, None) is not None

  async def list_grants(self, user_id):
    return [g for (u, _), g in self.grants.items() if u == user_id]

  async def revoke_grant(self, user_id, client_id, when):
    g = self.grants.get((user_id, client_id))
    if not g or g["revoked_at"]:
      return False
    g["revoked_at"] = when.isoformat()
    return True

  async def restore_grant(self, user_id, client_id):
    g = self.grants.get((user_id, client_id))
    if not g or not g["revoked_at"]:
      return False
    g["revoked_at"] = None
    return True


@pytest.fixture
def setup(monkeypatch):
  repo = FakeRepo()
  stored = {}
  events = []
  monkeypatch.setattr(mod, "get_setting", lambda key, default=None: stored.get(key, default))
  monkeypatch.setattr(mod, "set_setting", lambda key, value: stored.__setitem__(key, value))
  monkeypatch.setattr(mod, "log_security_event", lambda kind, **f: events.append((kind, f)))
  config = mcp_oauth.OAuthConfig("https://idp.example.org", "https://idp.example.org/jwks", "https://fa.example.org/mcp")
  monkeypatch.setattr(mod.mcp_oauth, "load_config", lambda settings: config)
  app = FastAPI()
  app.include_router(mod.router, prefix="/api")
  app.include_router(mod.connections_router, prefix="/api")
  app.dependency_overrides[get_mcp_access_repository] = lambda: repo
  app.dependency_overrides[get_current_admin_user] = lambda: ADMIN
  app.dependency_overrides[get_current_user] = lambda: USER
  return TestClient(app), repo, stored, events, app


def _create(client, **over):
  body = {"name": "Claude", "oauth_client_id": "claude-app", "allowed_scopes": ["knowledge:read"], **over}
  return client.post("/api/mcp-clients", json=body)


def test_a_new_client_starts_at_the_lowest_ceiling(setup):
  client, repo, _, events, _ = setup
  res = _create(client)
  assert res.status_code == 201 and res.json()["classification_ceiling"] == "public"
  assert repo.clients["c1"]["created_by"] == "admin-1"
  assert events[-1][0] == "mcp_client_admin" and events[-1][1]["action"] == "create"
  assert [c["name"] for c in client.get("/api/mcp-clients").json()] == ["Claude"]


def test_the_administrator_sets_and_changes_the_ceiling(setup):
  client, _, _, events, _ = setup
  assert _create(client, classification_ceiling="internal").json()["classification_ceiling"] == "internal"
  res = client.patch("/api/mcp-clients/c1", json={"classification_ceiling": "public", "status": "disabled"})
  assert res.status_code == 200 and res.json()["classification_ceiling"] == "public" and res.json()["status"] == "disabled"
  assert events[-1][1]["changed"] == ["classification_ceiling", "status"]


@pytest.mark.parametrize("over", [
  {"classification_ceiling": "confidential"}, {"allowed_scopes": ["admin:all"]},
  {"allowed_origins": ["http://insecure.example.org"]}, {"allowed_origins": ["https://x.org/path"]},
  {"oauth_client_id": "has space"}, {"name": ""},
])
def test_invalid_clients_are_rejected(setup, over):
  assert _create(setup[0], **over).status_code == 422


def test_invalid_updates_are_rejected(setup):
  client = setup[0]
  _create(client)
  for body in ({"classification_ceiling": "secret"}, {"allowed_scopes": ["nope"]}, {"allowed_origins": ["ftp://x"]},
               {"status": "deleted"}):
    assert client.patch("/api/mcp-clients/c1", json=body).status_code == 422
  assert client.patch("/api/mcp-clients/c1", json={"allowed_scopes": ["documents:read"], "allowed_origins": ["https://a.org/"]}).status_code == 200


def test_duplicates_and_missing_clients(setup):
  client = setup[0]
  _create(client)
  assert _create(client).status_code == 409
  _create(client, name="Gemini", oauth_client_id="gemini-app")
  assert client.patch("/api/mcp-clients/c2", json={"name": "taken"}).status_code == 409
  assert client.patch("/api/mcp-clients/nope", json={"status": "disabled"}).status_code == 404
  assert client.delete("/api/mcp-clients/nope").status_code == 404
  assert client.delete("/api/mcp-clients/c1").status_code == 204


def test_the_switch_needs_the_identity_provider_configured(setup, monkeypatch):
  client, _, stored, events, _ = setup
  state = client.get("/api/mcp-clients/status").json()
  assert state == {"enabled": False, "configured": True, "issuer": "https://idp.example.org", "audience": "https://fa.example.org/mcp"}
  assert client.put("/api/mcp-clients/status", json={"enabled": True}).json()["enabled"] is True
  assert stored == {"mcp_external_enabled": True} and events[-1][1] == {"user": "admin-1", "action": "switch", "enabled": True}
  monkeypatch.setattr(mod.mcp_oauth, "load_config", lambda settings: None)
  assert client.put("/api/mcp-clients/status", json={"enabled": True}).status_code == 409
  assert client.put("/api/mcp-clients/status", json={"enabled": False}).status_code == 200
  assert client.get("/api/mcp-clients/status").json()["issuer"] is None


def test_a_user_manages_only_their_own_connections(setup):
  client, repo, _, events, _ = setup
  repo.grants[("u1", "c1")] = {"client_id": "c1", "user_id": "u1", "revoked_at": None, "client_name": "Claude"}
  repo.grants[("u2", "c1")] = {"client_id": "c1", "user_id": "u2", "revoked_at": None, "client_name": "Claude"}
  assert [g["user_id"] for g in client.get("/api/me/mcp-connections").json()] == ["u1"]
  assert client.post("/api/me/mcp-connections/c1/restore").status_code == 404  # nothing revoked yet
  assert client.delete("/api/me/mcp-connections/c1").status_code == 204
  assert client.delete("/api/me/mcp-connections/c1").status_code == 404
  assert repo.grants[("u2", "c1")]["revoked_at"] is None
  assert client.post("/api/me/mcp-connections/c1/restore").status_code == 204
  assert [e[1]["action"] for e in events if e[0] == "mcp_connection"] == ["revoke", "restore"]
  assert client.delete("/api/me/mcp-connections/other").status_code == 404


def test_ordinary_users_cannot_reach_the_admin_routes(setup):
  from fastapi import HTTPException

  client, _, _, _, app = setup

  def deny():
    raise HTTPException(status_code=403, detail="Acceso restringido a administradores.")
  app.dependency_overrides[get_current_admin_user] = deny
  assert client.get("/api/mcp-clients").status_code == 403
  assert _create(client).status_code == 403
  assert client.put("/api/mcp-clients/status", json={"enabled": True}).status_code == 403
