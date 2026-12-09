"""Project repository against a real PostgreSQL (skipped without TEST_DATABASE_URL)."""

from __future__ import annotations

import pytest

from app.db.repositories.project_repository import ProjectRepository
from app.db.repositories.user_repository import UserRepository


@pytest.mark.asyncio
async def test_projects_members_and_visibility(pg_async_session):
  users = UserRepository(pg_async_session)
  repo = ProjectRepository(pg_async_session)
  ana = await users.create_user_with_password("ana", "hash", "salt")
  bob = await users.create_user_with_password("bob", "hash", "salt")

  alfa = await repo.create(key="ALFA", name="Alfa", created_by=ana["id"])
  await repo.create(key="BETA", name="Beta")
  assert (await repo.get_by_key("ALFA"))["id"] == alfa["id"]

  await repo.set_member(alfa["id"], ana["id"], "viewer")
  member = await repo.set_member(alfa["id"], ana["id"], "editor")  # second call changes the role
  assert member["role"] == "editor" and len(await repo.list_members(alfa["id"])) == 1

  assert await repo.member_project_ids(ana["id"]) == [alfa["id"]]
  assert [p["key"] for p in await repo.list_for_user(ana["id"])] == ["ALFA"]
  assert await repo.list_for_user(bob["id"]) == []
  assert [p["key"] for p in await repo.list_all()] == ["ALFA", "BETA"]

  assert (await repo.update(alfa["id"], archived=True))["archived"] is True
  assert await repo.remove_member(alfa["id"], ana["id"]) is True
  assert await repo.remove_member(alfa["id"], ana["id"]) is False
