"""One-time path migration from repo-local/ to OS user data directory.

Safe to call multiple times checks a sentinel file before proceeding.
"""
from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Callable

from app.core.settings import ROOT_DIR, SETTINGS_DIR, USER_DATA_DIR

logger = logging.getLogger(__name__)

SENTINEL_FILE = SETTINGS_DIR / ".migrated_v2"
OLD_LOCAL_DIR = ROOT_DIR / "local"

_DIRS_TO_MIGRATE = (
  "settings",
  "transcriptions",
  "templates",
  "ai",
  "knowledge",
  "connections",
  "history",
)


def _mark_done() -> None:
  SENTINEL_FILE.parent.mkdir(parents=True, exist_ok=True)
  SENTINEL_FILE.write_text("done", encoding="utf-8")


def _copy_logged(copy: Callable[[Path, Path], object], src: Path, dst: Path) -> None:
  """Copy with the given function, logging instead of failing the whole migration."""
  try:
    copy(src, dst)
  except Exception as exc:
    logger.warning(f"Error copying {src} to {dst}: {exc}")


def _merge_missing_files(src: Path, dst: Path) -> None:
  """Copy the files of src that dst does not have yet."""
  for item in src.glob("**/*"):
    target = dst / item.relative_to(src)
    if item.is_file() and not target.exists():
      target.parent.mkdir(parents=True, exist_ok=True)
      _copy_logged(shutil.copy2, item, target)


def _migrate_dir(name: str) -> None:
  src = OLD_LOCAL_DIR / name
  dst = USER_DATA_DIR / name
  if not src.exists():
    return
  if dst.exists():
    _merge_missing_files(src, dst)
  else:
    _copy_logged(shutil.copytree, src, dst)


def migrate_paths_if_needed() -> None:
  if SENTINEL_FILE.exists():
    return
  if OLD_LOCAL_DIR.exists():
    for name in _DIRS_TO_MIGRATE:
      _migrate_dir(name)
    logger.info(f"Path migration complete. Data is now at: {USER_DATA_DIR}")
  _mark_done()
