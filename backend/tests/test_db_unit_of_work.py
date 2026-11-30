"""Units of work: they own a session, expose repositories, and commit, roll back and close it."""

from __future__ import annotations

import contextlib

import pytest

from app.db import database
from app.db.unit_of_work import AsyncUnitOfWork, SyncUnitOfWork


class Session:
  def __init__(self):
    self.calls: list[str] = []

  def commit(self):
    self.calls.append("commit")

  def rollback(self):
    self.calls.append("rollback")

  def close(self):
    self.calls.append("close")


class AsyncSessionStub:
  """Methods answer awaitables, like an AsyncSession."""

  def __init__(self):
    self.calls: list[str] = []

  async def commit(self):
    self.calls.append("commit")

  async def rollback(self):
    self.calls.append("rollback")

  async def close(self):
    self.calls.append("close")


class Bare:
  """A session with no commit, rollback or close."""


# ----------------------------------------------------------------------------- sync


def test_a_sync_unit_of_work_exposes_its_repositories_on_the_session():
  session = Session()
  with SyncUnitOfWork(lambda: session) as uow:
    assert uow.session is session
    assert all(repo is not None for repo in (uow.secrets, uow.settings, uow.integrations, uow.model_catalog))
    assert uow.secrets.session is session and uow.settings.session is session


def test_leaving_cleanly_closes_the_session_without_rolling_back():
  session = Session()
  with SyncUnitOfWork(lambda: session) as uow:
    uow.commit()
  assert session.calls == ["commit", "close"]


def test_leaving_with_an_error_rolls_back_then_closes():
  session = Session()
  with pytest.raises(ValueError):
    with SyncUnitOfWork(lambda: session):
      raise ValueError("boom")
  assert session.calls == ["rollback", "close"]


def test_a_session_without_transaction_methods_is_tolerated():
  with SyncUnitOfWork(Bare) as uow:
    uow.commit()
    uow.rollback()


def test_before_entering_there_is_nothing_to_commit():
  uow = SyncUnitOfWork()
  uow.commit()
  uow.rollback()


def test_the_default_session_comes_from_the_database_module_and_is_released_through_it(monkeypatch):
  session = Session()
  events = []

  @contextlib.contextmanager
  def fake_get_sync_db():
    events.append("open")
    yield session
    events.append("release")

  monkeypatch.setattr(database, "get_sync_db", fake_get_sync_db)
  with SyncUnitOfWork() as uow:
    assert uow.session is session
  assert events == ["open", "release"]
  assert session.calls == []


# ----------------------------------------------------------------------------- async


@pytest.mark.asyncio
async def test_an_async_unit_of_work_exposes_its_repositories_on_the_session():
  session = AsyncSessionStub()
  async with AsyncUnitOfWork(lambda: session) as uow:
    assert uow.session is session
    repos = (uow.users, uow.mcp_servers, uow.organizations, uow.chat, uow.standups, uow.prds, uow.test_plans)
    assert all(repo is not None for repo in repos)
    assert all(repo is not None for repo in (uow.ai_templates, uow.transcriptions, uow.corporate_templates))


@pytest.mark.asyncio
async def test_async_leaving_cleanly_awaits_commit_and_close():
  session = AsyncSessionStub()
  async with AsyncUnitOfWork(lambda: session) as uow:
    await uow.commit()
  assert session.calls == ["commit", "close"]


@pytest.mark.asyncio
async def test_async_leaving_with_an_error_rolls_back_then_closes():
  session = AsyncSessionStub()
  with pytest.raises(ValueError):
    async with AsyncUnitOfWork(lambda: session):
      raise ValueError("boom")
  assert session.calls == ["rollback", "close"]


@pytest.mark.asyncio
async def test_plain_session_methods_are_called_too():
  session = Session()
  async with AsyncUnitOfWork(lambda: session) as uow:
    await uow.commit()
    await uow.rollback()
  assert session.calls == ["commit", "rollback", "close"]


@pytest.mark.asyncio
async def test_an_async_session_without_methods_is_tolerated():
  async with AsyncUnitOfWork(Bare) as uow:
    await uow.commit()
    await uow.rollback()


@pytest.mark.asyncio
async def test_before_entering_there_is_nothing_to_commit():
  uow = AsyncUnitOfWork()
  await uow.commit()
  await uow.rollback()


@pytest.mark.asyncio
async def test_the_default_async_session_comes_from_the_database_module_and_is_released_through_it(monkeypatch):
  session = AsyncSessionStub()
  events = []

  @contextlib.asynccontextmanager
  async def fake_get_db():
    events.append("open")
    yield session
    events.append("release")

  monkeypatch.setattr(database, "get_db", fake_get_db)
  async with AsyncUnitOfWork() as uow:
    assert uow.session is session
  assert events == ["open", "release"]
  assert session.calls == []


@pytest.mark.asyncio
async def test_an_error_inside_the_default_async_session_is_rolled_back_and_propagated(monkeypatch):
  session = AsyncSessionStub()

  @contextlib.asynccontextmanager
  async def fake_get_db():
    yield session

  monkeypatch.setattr(database, "get_db", fake_get_db)
  with pytest.raises(ValueError):
    async with AsyncUnitOfWork():
      raise ValueError("boom")
  assert session.calls == ["rollback"]
