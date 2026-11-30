"""Shared steps of the startup migrations: advisory lock, add column, and the locked run."""

from __future__ import annotations

import logging
from contextlib import contextmanager

import pytest

from app.core import schema_migration as sm


class Bind:
  def __init__(self, dialect):
    self.dialect = type("Dialect", (), {"name": dialect})()


class Session:
  def __init__(self, dialect="postgresql", fail_lock=False):
    self.dialect = dialect
    self.fail_lock = fail_lock
    self.statements: list[str] = []
    self.rollbacks = 0

  def execute(self, statement):
    if self.fail_lock:
      raise RuntimeError("no lock")
    self.statements.append(str(statement))

  def get_bind(self):
    return Bind(self.dialect)

  def rollback(self):
    self.rollbacks += 1


def opener(session):
  @contextmanager
  def open_session():
    yield session

  return open_session


# ----------------------------------------------------------------------------- lock


def test_the_advisory_lock_is_only_taken_on_postgresql_and_only_when_available():
  assert sm.take_lock(Session(), "sqlite", 7) is False
  session = Session()
  assert sm.take_lock(session, "postgresql", 7) is True
  assert session.statements == ["SELECT pg_advisory_xact_lock(7);"]


def test_a_failed_lock_is_logged_and_the_migration_goes_on_without_it(caplog):
  with caplog.at_level(logging.DEBUG, logger=sm.logger.name):
    assert sm.take_lock(Session(fail_lock=True), "postgresql", 7) is False
  assert "Advisory lock acquisition skipped or failed: no lock" in caplog.text


# ----------------------------------------------------------------------------- columns


def test_columns_are_added_with_the_syntax_of_the_dialect():
  pg, generic = Session(), Session("sqlite")
  sm.add_column(pg, "postgresql", "transcriptions", "user_id", "VARCHAR(64)", "VARCHAR(64)")
  sm.add_column(generic, "sqlite", "transcriptions", "started_at", "TIMESTAMP WITH TIME ZONE", "TIMESTAMP")
  assert pg.statements == ["ALTER TABLE transcriptions ADD COLUMN IF NOT EXISTS user_id VARCHAR(64);"]
  assert generic.statements == ["ALTER TABLE transcriptions ADD COLUMN started_at TIMESTAMP;"]


# ----------------------------------------------------------------------------- locked run


def test_the_work_receives_the_session_bind_and_dialect_and_its_result_is_returned():
  seen = {}

  def work(session, bind, dialect):
    seen.update(session=session, bind=bind, dialect=dialect)
    return ["col"]

  session = Session("sqlite")
  assert sm.run_locked(opener(session), 1, "Label", work) == ["col"]
  assert seen["session"] is session and seen["dialect"] == "sqlite" and seen["bind"].dialect.name == "sqlite"


def test_the_lock_is_taken_first_and_released_by_a_rollback_on_postgresql():
  session = Session()
  sm.run_locked(opener(session), 42, "Label", lambda *args: [])
  assert session.statements == ["SELECT pg_advisory_xact_lock(42);"]
  assert session.rollbacks == 1


def test_without_a_lock_there_is_nothing_to_roll_back():
  for session in (Session("sqlite"), Session(fail_lock=True)):
    sm.run_locked(opener(session), 42, "Label", lambda *args: [])
    assert session.rollbacks == 0


def test_a_failure_releases_the_lock_logs_and_raises_a_runtime_error(caplog):
  session = Session()

  def work(*args):
    raise ValueError("ddl failed")

  with caplog.at_level(logging.ERROR, logger=sm.logger.name):
    with pytest.raises(RuntimeError, match="Label failed: ddl failed") as info:
      sm.run_locked(opener(session), 42, "Label", work)
  assert isinstance(info.value.__cause__, ValueError)
  assert session.rollbacks == 1
  assert "Label failed: ddl failed" in caplog.text


def test_a_failure_to_open_the_session_is_reported_the_same_way():
  @contextmanager
  def broken():
    raise ConnectionError("down")
    yield

  with pytest.raises(RuntimeError, match="Label failed: down"):
    sm.run_locked(broken, 1, "Label", lambda *args: [])


# ----------------------------------------------------------------------------- missing columns


class Inspector:
  def __init__(self, columns=None):
    self.columns = columns

  def has_table(self, table):
    return self.columns is not None

  def get_columns(self, table):
    return [{"name": name} for name in self.columns]


COLUMNS = {"a": ("TEXT", "TEXT"), "b": ("INTEGER", "INT")}


def test_only_the_missing_columns_are_added():
  session = Session()
  assert sm.add_missing_columns(session, Inspector(["a"]), "postgresql", "t", COLUMNS) == ["b"]
  assert session.statements == ["ALTER TABLE t ADD COLUMN IF NOT EXISTS b INTEGER;"]


def test_nothing_is_added_when_every_column_exists():
  session = Session()
  assert sm.add_missing_columns(session, Inspector(["a", "b", "c"]), "postgresql", "t", COLUMNS) == []
  assert session.statements == []


def test_a_missing_table_is_reported_as_none_and_logged(caplog):
  session = Session()
  with caplog.at_level(logging.INFO, logger=sm.logger.name):
    assert sm.add_missing_columns(session, Inspector(None), "postgresql", "t", COLUMNS) is None
  assert "Table t does not exist yet; nothing to migrate." in caplog.text
  assert session.statements == []
