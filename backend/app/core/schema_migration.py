"""Steps shared by the idempotent startup migrations that add columns to an existing table."""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)


def take_lock(session: Any, dialect: str, lock_id: int) -> bool:
  """PostgreSQL transaction advisory lock, so concurrent starts do not migrate at once."""
  if dialect != "postgresql":
    return False
  try:
    session.execute(text(f"SELECT pg_advisory_xact_lock({lock_id});"))
    return True
  except Exception as lock_exc:
    logger.debug("Advisory lock acquisition skipped or failed: %s", lock_exc)
    return False


def add_column(session: Any, dialect: str, table: str, name: str, pg_type: str, generic_type: str) -> None:
  if dialect == "postgresql":
    session.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {pg_type};"))
  else:
    session.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {generic_type};"))


def add_missing_columns(
  session: Any, inspector: Any, dialect: str, table: str, columns: dict[str, tuple[str, str]]
) -> Optional[list[str]]:
  """Add the columns the table lacks and answer their names; None when the table does not exist yet."""
  if not inspector.has_table(table):
    logger.info("Table %s does not exist yet; nothing to migrate.", table)
    return None
  existing = {col["name"] for col in inspector.get_columns(table)}
  added = [name for name in columns if name not in existing]
  for name in added:
    add_column(session, dialect, table, name, *columns[name])
  return added


def run_locked(open_session: Callable[[], Any], lock_id: int, label: str, work: Callable[[Any, Any, str], list[str]]) -> list[str]:
  """Run a migration step inside a session holding the advisory lock; failures raise RuntimeError."""
  added: list[str] = []
  try:
    with open_session() as session:
      bind = session.get_bind()
      dialect = bind.dialect.name
      has_lock = take_lock(session, dialect, lock_id)
      try:
        added = work(session, bind, dialect)
      finally:
        # The transaction lock is released by this transaction's commit/rollback. A session lock leaked
        # here: after commit, the unlock could run on another pooled connection and never release it.
        if has_lock:
          session.rollback()  # no-op after commit; releases the lock on early-exit paths
  except Exception as exc:
    logger.error("%s failed: %s", label, exc)
    raise RuntimeError(f"{label} failed: {exc}") from exc
  return added
