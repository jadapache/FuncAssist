"""Projects API: admins create projects and manage members; members only see their own."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import deps, projects


class MemoryProjects:
  def __init__(self):
    self.items: dict[str, dict] = {}
    self.members: dict[tuple[str, str], dict] = {}

  async def list_all(self):
    return sorted(self.items.values(), key=lambda p: p["name"])

  async def list_for_user(self, user_id):
    return [p for p in await self.list_all() if (p["id"], user_id) in self.members]

  async def get(self, project_id):
    return self.items.get(project_id)

  async def get_by_key(self, key):
    return next((p for p in self.items.values() if p["key"] == key), None)

  async def create(self, *, key, name, description="", created_by=None):
    project = {"id": f"id-{key}", "key": key, "name": name, "description": description, "archived": False, "created_by": created_by}
    self.items[project["id"]] = project
    return project

  async def update(self, project_id, **fields):
    self.items[project_id].update({k: v for k, v in fields.items() if v is not None})
    return self.items[project_id]

  async def list_members(self, project_id):
    return [m for (pid, _), m in self.members.items() if pid == project_id]

  async def get_member(self, project_id, user_id):
    return self.members.get((project_id, user_id))

  async def set_member(self, project_id, user_id, role="editor"):
    member = {"project_id": project_id, "user_id": user_id, "role": role}
    self.members[(project_id, user_id)] = member
    return member

  async def remove_member(self, project_id, user_id):
    return self.members.pop((project_id, user_id), None) is not None


@pytest.fixture
def store():
  return MemoryProjects()


@pytest.fixture
def client_as(store):
  known_users = {"u-admin", "u-ana", "u-bob"}

  async def get_user(user_id):
    return {"id": user_id} if user_id in known_users else None

  @asynccontextmanager
  async def factory():
    async def commit():
      return None

    async def approved():
      return [{"id": "u-ana", "username": "ana", "full_name": "Ana", "password_hash": "x"}]

    yield SimpleNamespace(
      projects=store, users=SimpleNamespace(get_by_id=get_user, get_approved_users=approved), commit=commit
    )

  def make(user):
    app = FastAPI()
    app.include_router(projects.router, prefix="/api")
    app.dependency_overrides[deps.get_current_user] = lambda: user
    app.dependency_overrides[projects.get_uow_factory] = lambda: factory
    # conftest lets every test app through admin checks; these tests exercise the real one.
    app.dependency_overrides.pop(deps.get_current_admin_user, None)
    return TestClient(app)

  return make


ADMIN = {"id": "u-admin", "role": "admin"}
ANA = {"id": "u-ana", "role": "funcional"}
BOB = {"id": "u-bob", "role": "dev"}


def test_only_admins_create_projects_and_keys_are_unique(client_as):
  admin = client_as(ADMIN)
  created = admin.post("/api/projects", json={"key": "mod-01", "name": "Modernización"})
  assert created.status_code == 201 and created.json()["project"]["key"] == "MOD-01"
  assert admin.post("/api/projects", json={"key": "MOD-01", "name": "Otro"}).status_code == 409
  assert admin.post("/api/projects", json={"key": "1x", "name": "Mala clave"}).status_code == 422
  assert client_as(ANA).post("/api/projects", json={"key": "ANA", "name": "x"}).status_code == 403


def test_members_see_only_their_projects(client_as):
  admin = client_as(ADMIN)
  admin.post("/api/projects", json={"key": "ALFA", "name": "Alfa"})
  admin.post("/api/projects", json={"key": "BETA", "name": "Beta"})
  assert admin.put("/api/projects/id-ALFA/members/u-ana", json={"role": "viewer"}).json()["member"]["role"] == "viewer"
  assert [p["key"] for p in client_as(ANA).get("/api/projects").json()["projects"]] == ["ALFA"]
  assert client_as(BOB).get("/api/projects").json()["projects"] == []
  assert [p["key"] for p in admin.get("/api/projects").json()["projects"]] == ["ALFA", "BETA"]


def test_member_lists_are_hidden_from_non_members(client_as):
  admin = client_as(ADMIN)
  admin.post("/api/projects", json={"key": "ALFA", "name": "Alfa"})
  admin.put("/api/projects/id-ALFA/members/u-ana", json={})
  assert len(client_as(ANA).get("/api/projects/id-ALFA/members").json()["members"]) == 1
  assert client_as(BOB).get("/api/projects/id-ALFA/members").status_code == 404
  assert admin.get("/api/projects/id-NOPE/members").status_code == 404


def test_membership_management_is_admin_only_and_validated(client_as):
  admin = client_as(ADMIN)
  admin.post("/api/projects", json={"key": "ALFA", "name": "Alfa"})
  assert client_as(ANA).put("/api/projects/id-ALFA/members/u-ana", json={}).status_code == 403
  assert admin.put("/api/projects/id-ALFA/members/ghost", json={}).status_code == 404
  assert admin.put("/api/projects/id-NOPE/members/u-ana", json={}).status_code == 404
  assert admin.put("/api/projects/id-ALFA/members/u-ana", json={"role": "boss"}).status_code == 422
  admin.put("/api/projects/id-ALFA/members/u-ana", json={})
  assert admin.delete("/api/projects/id-ALFA/members/u-ana").json() == {"ok": True}
  assert admin.delete("/api/projects/id-ALFA/members/u-ana").status_code == 404


def test_admin_updates_and_archives(client_as):
  admin = client_as(ADMIN)
  admin.post("/api/projects", json={"key": "ALFA", "name": "Alfa"})
  updated = admin.patch("/api/projects/id-ALFA", json={"archived": True, "name": "Alfa 2"}).json()["project"]
  assert updated["archived"] is True and updated["name"] == "Alfa 2"
  assert admin.patch("/api/projects/id-NOPE", json={"name": "x"}).status_code == 404


def test_assignable_users_are_admin_only_and_hide_secrets(client_as):
  assert client_as(ADMIN).get("/api/projects/assignable-users").json() == {
    "users": [{"id": "u-ana", "username": "ana", "full_name": "Ana"}]
  }
  assert client_as(ANA).get("/api/projects/assignable-users").status_code == 403
