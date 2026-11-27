"""Idempotent schema migration: rolling conversation summary columns on chat_sessions.

Adds:
  - chat_sessions.history_summary            TEXT         NULL
  - chat_sessions.history_summary_key        VARCHAR(80)  NULL
  - chat_sessions.history_summary_updated_at TIMESTAMPTZ  NULL

`Base.metadata.create_all` only creates missing tables; it never adds columns to existing
ones, so environments created before this change need this migration. It runs on startup
(see app/main.py) and can be run manually: `python -m scripts.migrate_chat_history_summary`.

Safe to run repeatedly and concurrently (PostgreSQL advisory lock + IF NOT EXISTS).
"""

from __future__ import annotations

import logging

from sqlalchemy import inspect, text

from app.core.schema_migration import add_missing_columns, run_locked
from app.db.database import get_sync_db

logger = logging.getLogger(__name__)

CHAT_HISTORY_MIGRATION_LOCK_ID = 928374102938471305
TABLE = "chat_sessions"

# column name -> (PostgreSQL type, generic SQL type for other dialects)
COLUMNS: dict[str, tuple[str, str]] = {
  "history_summary": ("TEXT", "TEXT"),
  "history_summary_key": ("VARCHAR(80)", "VARCHAR(80)"),
  "history_summary_updated_at": ("TIMESTAMP WITH TIME ZONE", "TIMESTAMP"),
}


def _add_missing(session, bind, dialect: str) -> list[str]:
  added = add_missing_columns(session, inspect(bind), dialect, TABLE, COLUMNS)
  if added is None:
    # Fresh database: create_all will create the table with the new columns.
    return []
  session.commit()
  if added:
    logger.info("Added columns to %s: %s", TABLE, ", ".join(added))
  else:
    logger.info("Chat history summary schema already up to date.")
  return added


def migrate_chat_history_summary_if_needed() -> list[str]:
  """Add the summary columns when missing. Returns the columns that were added.

  Raises RuntimeError on failure so a broken schema is not silently served.
  """
  return run_locked(
    lambda: get_sync_db(), CHAT_HISTORY_MIGRATION_LOCK_ID, "Chat history summary migration", _add_missing
  )


def rollback_chat_history_summary() -> list[str]:
  """Drop the summary columns (manual rollback only; summaries are regenerable caches)."""
  dropped: list[str] = []
  with get_sync_db() as session:
    bind = session.get_bind()
    inspector = inspect(bind)
    if not inspector.has_table(TABLE):
      return dropped
    existing = {col["name"] for col in inspector.get_columns(TABLE)}
    for name in COLUMNS:
      if name in existing:
        session.execute(text(f"ALTER TABLE {TABLE} DROP COLUMN {name};"))
        dropped.append(name)
    session.commit()
  return dropped
