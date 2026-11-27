"""User and organization repositories against a real PostgreSQL (skipped without TEST_DATABASE_URL)."""

from __future__ import annotations

import pytest
import pytest_asyncio

from app.db.repositories.organization_repository import OrganizationRepository
from app.db.repositories.user_repository import UserRepository


@pytest.fixture
def users(pg_async_session):
  return UserRepository(pg_async_session)


@pytest.fixture
def orgs(pg_async_session):
  return OrganizationRepository(pg_async_session)


async def make_user(users, name, **fields):
  return await users.create_user_with_password(name, "hash", "salt", **fields)


# ----------------------------------------------------------------------------- users


@pytest.mark.asyncio
async def test_the_first_user_becomes_an_approved_admin_and_the_next_ones_keep_what_they_asked(users):
  first = await make_user(users, "ana", role="user", status="pending")
  second = await make_user(users, "bob", role="qa", status="pending")
  assert (first["role"], first["status"]) == ("admin", "approved")
  assert (second["role"], second["status"]) == ("qa", "pending")
  assert await users.count() == 2


@pytest.mark.asyncio
async def test_a_user_without_a_full_name_shows_the_username(users):
  assert (await make_user(users, "ana"))["full_name"] == "ana"
  assert (await make_user(users, "bob", full_name="Bob B", email="b@x.co"))["full_name"] == "Bob B"


@pytest.mark.asyncio
async def test_users_are_found_by_id_and_by_username_only_when_they_exist(users):
  ana = await make_user(users, "ana")
  await make_user(users, "bob")
  assert (await users.get_by_id(ana["id"]))["username"] == "ana"
  assert (await users.get_by_username("bob"))["username"] == "bob"
  assert await users.get_by_id("missing") is None
  assert await users.get_by_username("missing") is None


@pytest.mark.asyncio
async def test_pending_and_approved_users_are_listed_separately_newest_first(users):
  await make_user(users, "ana")
  b = await make_user(users, "bob")
  c = await make_user(users, "cy")
  assert {u["username"] for u in await users.get_approved_users()} == {"ana"}
  assert [u["username"] for u in await users.get_pending_users()] == ["cy", "bob"]
  await users.update_user_status(b["id"], "approved")
  assert [u["username"] for u in await users.get_approved_users()] == ["bob", "ana"]
  assert [u["username"] for u in await users.get_pending_users()] == ["cy"]
  assert c["id"]


@pytest.mark.asyncio
async def test_a_status_change_returns_the_updated_user_or_none(users):
  await make_user(users, "ana")
  bob = await make_user(users, "bob")
  updated = await users.update_user_status(bob["id"], "rejected")
  assert updated["status"] == "rejected"
  assert (await users.get_by_id(bob["id"]))["status"] == "rejected"
  assert await users.update_user_status("missing", "approved") is None


@pytest.mark.asyncio
async def test_an_update_sets_only_known_fields_and_returns_the_user(users):
  ana = await make_user(users, "ana")
  updated = await users.update(ana["id"], {"full_name": "Ana L", "bogus": 1})
  assert updated["full_name"] == "Ana L" and "bogus" not in updated
  assert await users.update("missing", {"full_name": "x"}) is None


@pytest.mark.asyncio
async def test_an_empty_update_just_returns_the_user(users):
  ana = await make_user(users, "ana")
  assert (await users.update(ana["id"], {}))["username"] == "ana"
  assert await users.update("missing", {}) is None


@pytest.mark.asyncio
async def test_deleting_removes_only_that_user(users):
  ana = await make_user(users, "ana")
  bob = await make_user(users, "bob")
  assert await users.delete(bob["id"]) is True
  assert await users.delete(bob["id"]) is False
  assert await users.get_by_id(ana["id"]) is not None
  assert await users.count() == 1


# ----------------------------------------------------------------------------- organizations


@pytest.mark.asyncio
async def test_an_organization_is_found_by_id_and_by_slug(orgs):
  acme = await orgs.create_organization("Acme", "acme")
  await orgs.create_organization("Beta", "beta")
  assert (await orgs.get_by_id(acme["id"]))["slug"] == "acme"
  assert (await orgs.get_by_slug("beta"))["name"] == "Beta"
  assert await orgs.get_by_id("missing") is None
  assert await orgs.get_by_slug("missing") is None


@pytest_asyncio.fixture
async def members(users, orgs):
  ana = await make_user(users, "ana")
  bob = await make_user(users, "bob")
  acme = await orgs.create_organization("Acme", "acme")
  beta = await orgs.create_organization("Beta", "beta")
  return SimpleNamespaceLike(ana=ana["id"], bob=bob["id"], acme=acme["id"], beta=beta["id"])


class SimpleNamespaceLike:
  def __init__(self, **fields):
    self.__dict__.update(fields)


@pytest.mark.asyncio
async def test_members_are_added_with_a_default_role_and_listed_per_organization(orgs, members):
  added = await orgs.add_member(members.acme, members.ana)
  await orgs.add_member(members.acme, members.bob, role="admin")
  await orgs.add_member(members.beta, members.ana)
  assert added["role"] == "member"
  assert {m["user_id"]: m["role"] for m in await orgs.list_members(members.acme)} == {members.ana: "member", members.bob: "admin"}
  assert len(await orgs.list_members(members.beta)) == 1
  assert await orgs.list_members("missing") == []


@pytest.mark.asyncio
async def test_a_membership_is_found_only_for_its_organization_and_user(orgs, members):
  await orgs.add_member(members.acme, members.ana)
  assert (await orgs.get_member(members.acme, members.ana))["user_id"] == members.ana
  assert await orgs.get_member(members.beta, members.ana) is None
  assert await orgs.get_member(members.acme, members.bob) is None


@pytest.mark.asyncio
async def test_a_role_change_touches_only_that_membership(orgs, members):
  await orgs.add_member(members.acme, members.ana)
  await orgs.add_member(members.beta, members.ana)
  changed = await orgs.update_member_role(members.acme, members.ana, "owner")
  assert changed["role"] == "owner"
  assert (await orgs.get_member(members.beta, members.ana))["role"] == "member"
  assert await orgs.update_member_role(members.acme, members.bob, "owner") is None


@pytest.mark.asyncio
async def test_removing_a_member_keeps_the_other_memberships(orgs, members):
  await orgs.add_member(members.acme, members.ana)
  await orgs.add_member(members.beta, members.ana)
  assert await orgs.remove_member(members.acme, members.ana) is True
  assert await orgs.remove_member(members.acme, members.ana) is False
  assert await orgs.get_member(members.beta, members.ana) is not None
