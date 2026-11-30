"""McpAccessRepository against a real PostgreSQL: approved clients and the users' connections to them."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
import pytest_asyncio

from app.db.models import UserModel
from app.db.repositories.mcp_access_repository import McpAccessRepository

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def repo(pg_async_session):
  pg_async_session.add_all([UserModel(id="u1", username="ana"), UserModel(id="u2", username="bob")])
  await pg_async_session.flush()
  return McpAccessRepository(pg_async_session)


async def _client(repo, name="Claude", oauth="claude-app"):
  return await repo.create_client(f" {name} ", f" {oauth} ", ["b:read", "a:read", "a:read"], ["https://claude.ai"], "public", "u1")


async def test_client_lifecycle(repo):
  client = await _client(repo)
  assert client["name"] == "Claude" and client["oauth_client_id"] == "claude-app" and client["status"] == "approved"
  assert client["allowed_scopes"] == ["a:read", "b:read"] and client["classification_ceiling"] == "public"
  assert [c["name"] for c in await repo.list_clients()] == ["Claude"]
  assert (await repo.find_client_by_oauth_id("claude-app"))["id"] == client["id"]
  assert await repo.find_client_by_oauth_id("other") is None
  updated = await repo.update_client(
    client["id"], {"status": "disabled", "allowed_scopes": ["a:read"], "classification_ceiling": "internal", "name": None}
  )
  assert updated["status"] == "disabled" and updated["allowed_scopes"] == ["a:read"]
  assert updated["classification_ceiling"] == "internal" and updated["name"] == "Claude"
  assert await repo.update_client("missing", {"status": "x"}) is None
  assert (await repo.get_client(client["id"]))["status"] == "disabled" and await repo.get_client("missing") is None


async def test_a_connection_is_created_on_first_use_and_listed_for_its_user(repo):
  client = await _client(repo)
  assert await repo.get_grant("u1", client["id"]) is None
  assert await repo.record_use("u1", client["id"], NOW) is True
  assert (await repo.get_grant("u1", client["id"]))["last_used_at"] is not None
  listed = await repo.list_grants("u1")
  assert [g["client_name"] for g in listed] == ["Claude"] and listed[0]["classification_ceiling"] == "public"
  assert await repo.list_grants("u2") == []


async def test_a_revoked_connection_is_refused_until_the_user_restores_it(repo):
  client = await _client(repo)
  assert await repo.revoke_grant("u1", client["id"], NOW) is False  # nothing to revoke yet
  await repo.record_use("u1", client["id"], NOW)
  assert await repo.revoke_grant("u1", client["id"], NOW) is True
  assert await repo.revoke_grant("u1", client["id"], NOW) is False
  assert await repo.record_use("u1", client["id"], NOW) is False
  assert await repo.record_use("u2", client["id"], NOW) is True  # another user is not affected
  assert await repo.restore_grant("u1", client["id"]) is True
  assert await repo.restore_grant("u1", client["id"]) is False
  assert await repo.record_use("u1", client["id"], NOW) is True


async def test_deleting_a_client_removes_the_connections(repo):
  client = await _client(repo)
  await repo.record_use("u1", client["id"], NOW)
  assert await repo.delete_client(client["id"]) is True
  assert await repo.list_grants("u1") == []
  assert await repo.delete_client(client["id"]) is False
