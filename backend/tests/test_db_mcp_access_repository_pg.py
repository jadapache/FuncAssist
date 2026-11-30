"""McpAccessRepository against a real PostgreSQL: clients, token lookup by hash and revocation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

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


async def _token(repo, user="u1", client="c", digest="h" * 64, scopes=("knowledge:read",)):
  return await repo.create_token(user, client, "laptop", digest, "fa_mcp_ab", list(scopes), "https://x/mcp", NOW + timedelta(days=1))


async def test_client_lifecycle(repo):
  client = await repo.create_client(" Claude ", ["b:read", "a:read", "a:read"], ["https://claude.ai"], "u1")
  assert client["name"] == "Claude" and client["status"] == "approved"
  assert client["allowed_scopes"] == ["a:read", "b:read"]
  assert [c["name"] for c in await repo.list_clients()] == ["Claude"]
  updated = await repo.update_client(client["id"], {"status": "disabled", "allowed_scopes": ["a:read"], "name": None})
  assert updated["status"] == "disabled" and updated["allowed_scopes"] == ["a:read"] and updated["name"] == "Claude"
  assert await repo.update_client("missing", {"status": "x"}) is None
  assert (await repo.get_client(client["id"]))["status"] == "disabled" and await repo.get_client("missing") is None


async def test_token_lookup_returns_client_state_and_hides_the_hash(repo):
  client = await repo.create_client("Claude", ["knowledge:read"], [], None)
  created = await _token(repo, client=client["id"])
  assert "token_hash" not in created
  found = await repo.find_token("h" * 64)
  assert found["id"] == created["id"] and found["client_status"] == "approved"
  assert found["client_scopes"] == ["knowledge:read"]
  assert await repo.find_token("nope") is None


async def test_a_user_lists_and_revokes_only_their_tokens(repo):
  client = await repo.create_client("Claude", [], [], None)
  mine = await _token(repo, "u1", client["id"], "a" * 64)
  theirs = await _token(repo, "u2", client["id"], "b" * 64)
  assert [t["id"] for t in await repo.list_tokens("u1")] == [mine["id"]]
  assert (await repo.list_tokens("u1"))[0]["client_name"] == "Claude"
  assert await repo.revoke_token(theirs["id"], "u1", NOW) is False
  assert await repo.revoke_token(mine["id"], "u1", NOW) is True
  assert await repo.revoke_token(mine["id"], "u1", NOW) is False  # already revoked
  assert (await repo.find_token("a" * 64))["revoked_at"] is not None
  assert (await repo.find_token("b" * 64))["revoked_at"] is None


async def test_revoking_a_client_revokes_every_token_and_deleting_removes_them(repo):
  client = await repo.create_client("Claude", [], [], None)
  await _token(repo, "u1", client["id"], "a" * 64)
  await _token(repo, "u2", client["id"], "b" * 64)
  assert await repo.revoke_client_tokens(client["id"], NOW) == 2
  assert await repo.revoke_client_tokens(client["id"], NOW) == 0
  await repo.touch_token((await repo.find_token("a" * 64))["id"], NOW)
  assert (await repo.find_token("a" * 64))["last_used_at"] is not None
  assert await repo.delete_client(client["id"]) is True
  assert await repo.find_token("a" * 64) is None
  assert await repo.delete_client(client["id"]) is False
