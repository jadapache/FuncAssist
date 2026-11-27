"""Configuration: secrets read from files, the database URL and the CORS origins."""

from __future__ import annotations

import pytest

from app.core import settings as cfg
from app.core.settings import Settings


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
  for name in (
    "DATABASE_URL", "DATABASE_PASSWORD_FILE", "DATABASE_HOST", "DATABASE_PORT", "DATABASE_USER", "DATABASE_NAME",
    "SECRET_KEY_FILE", "PBKDF2_SALT_FILE",
  ):
    monkeypatch.delenv(name, raising=False)


def secret_file(tmp_path, content):
  path = tmp_path / "secret.txt"
  path.write_text(content, encoding="utf-8")
  return str(path)


# ----------------------------------------------------------------------------- secret files


def test_a_secret_file_is_read_and_trimmed(tmp_path):
  assert cfg._read_secret_file("X_FILE", secret_file(tmp_path, "  value\n")) == "value"


def test_an_unreadable_secret_file_is_refused_with_its_path(tmp_path):
  missing = str(tmp_path / "missing.txt")
  with pytest.raises(RuntimeError, match=f"X_FILE apunta a un archivo ilegible: {missing}"):
    cfg._read_secret_file("X_FILE", missing)


def test_an_empty_secret_file_is_refused_with_its_path(tmp_path):
  path = secret_file(tmp_path, "  \n")
  with pytest.raises(RuntimeError, match=f"X_FILE apunta a un archivo vacio: {path}"):
    cfg._read_secret_file("X_FILE", path)


def test_the_master_key_and_salt_are_taken_from_their_files(tmp_path, monkeypatch):
  monkeypatch.setenv("SECRET_KEY_FILE", secret_file(tmp_path, "key-from-file\n"))
  monkeypatch.setenv("PBKDF2_SALT", "kept")
  monkeypatch.delenv("PBKDF2_SALT_FILE", raising=False)
  monkeypatch.setenv("SECRET_KEY", "old")
  cfg._load_secret_files()
  import os

  assert os.environ["SECRET_KEY"] == "key-from-file"
  assert os.environ["PBKDF2_SALT"] == "kept"


def test_a_bad_secret_file_stops_the_startup(tmp_path, monkeypatch):
  monkeypatch.setenv("PBKDF2_SALT_FILE", str(tmp_path / "missing.txt"))
  with pytest.raises(RuntimeError, match="PBKDF2_SALT_FILE apunta a un archivo ilegible"):
    cfg._load_secret_files()


# ----------------------------------------------------------------------------- database url


def settings(**fields):
  return Settings.model_construct(**fields)


def test_without_any_configuration_there_is_no_database_url():
  assert settings(database_url=None).get_database_url() is None


def test_the_configured_url_is_trimmed():
  assert settings(database_url="  postgresql://u:p@h/db  ").get_database_url() == "postgresql://u:p@h/db"


def test_a_blank_url_counts_as_not_configured():
  assert settings(database_url="   ").get_database_url() is None


def test_the_environment_url_is_used_when_the_setting_is_empty(monkeypatch):
  monkeypatch.setenv("DATABASE_URL", "postgresql://env/db")
  assert settings(database_url=None).get_database_url() == "postgresql://env/db"


def test_the_setting_wins_over_the_environment(monkeypatch):
  monkeypatch.setenv("DATABASE_URL", "postgresql://env/db")
  assert settings(database_url="postgresql://cfg/db").get_database_url() == "postgresql://cfg/db"


@pytest.mark.parametrize(
  "url, expected",
  [
    ("postgresql://u@h/db", "postgresql+psycopg://u@h/db"),
    ("postgres://u@h/db", "postgresql+psycopg://u@h/db"),
    ("postgresql+psycopg://u@h/db", "postgresql+psycopg://u@h/db"),
    ("mysql://u@h/db", "mysql://u@h/db"),
  ],
)
def test_the_sqlalchemy_flavour_uses_the_psycopg_dialect(url, expected):
  assert settings(database_url=url).get_database_url(for_sqlalchemy=True) == expected


def test_the_plain_flavour_keeps_the_scheme():
  assert settings(database_url="postgres://u@h/db").get_database_url() == "postgres://u@h/db"


def test_the_url_is_built_from_a_password_file(tmp_path, monkeypatch):
  monkeypatch.setenv("DATABASE_PASSWORD_FILE", secret_file(tmp_path, "p@ss/word\n"))
  monkeypatch.setenv("DATABASE_HOST", "dbhost")
  monkeypatch.setenv("DATABASE_PORT", "6000")
  monkeypatch.setenv("DATABASE_USER", "us er")
  monkeypatch.setenv("DATABASE_NAME", "my db")
  assert settings(database_url=None).get_database_url() == "postgresql://us%20er:p%40ss%2Fword@dbhost:6000/my%20db"


def test_the_password_file_url_has_defaults_for_host_port_user_and_name(tmp_path, monkeypatch):
  monkeypatch.setenv("DATABASE_PASSWORD_FILE", secret_file(tmp_path, "pw"))
  assert settings(database_url=None).get_database_url() == "postgresql://funcassist:pw@db:5432/funcassist"
  assert settings(database_url=None).get_database_url(for_sqlalchemy=True) == "postgresql+psycopg://funcassist:pw@db:5432/funcassist"


def test_an_explicit_url_wins_over_the_password_file(tmp_path, monkeypatch):
  monkeypatch.setenv("DATABASE_PASSWORD_FILE", str(tmp_path / "missing.txt"))
  assert settings(database_url="postgresql://cfg/db").get_database_url() == "postgresql://cfg/db"


def test_a_missing_password_file_is_refused(tmp_path, monkeypatch):
  monkeypatch.setenv("DATABASE_PASSWORD_FILE", str(tmp_path / "missing.txt"))
  with pytest.raises(RuntimeError, match="DATABASE_PASSWORD_FILE apunta a un archivo ilegible"):
    settings(database_url=None).get_database_url()


def test_an_empty_password_file_is_refused(tmp_path, monkeypatch):
  monkeypatch.setenv("DATABASE_PASSWORD_FILE", secret_file(tmp_path, "\n"))
  with pytest.raises(RuntimeError, match="DATABASE_PASSWORD_FILE apunta a un archivo vacio"):
    settings(database_url=None).get_database_url()


# ----------------------------------------------------------------------------- cors


def cors(listed="", frontend="http://front/", backend="http://back/"):
  return set(settings(cors_origins_str=listed, frontend_url=frontend, backend_url=backend).cors_origins)


def test_a_wildcard_allows_everything():
  assert settings(cors_origins_str=" * ", frontend_url="http://f", backend_url="http://b").cors_origins == ["*"]


def test_the_app_urls_and_the_desktop_origins_are_always_allowed_without_trailing_slashes():
  origins = cors()
  assert {"http://front", "http://back", "http://localhost:5173", "tauri://localhost", "https://tauri.localhost"} <= origins
  assert "http://front/" not in origins


def test_listed_origins_are_added_trimmed_and_without_trailing_slashes():
  origins = cors(" https://a.example/ , ,https://b.example ")
  assert {"https://a.example", "https://b.example"} <= origins
  assert "" not in origins


def test_an_empty_list_adds_nothing():
  assert cors("") == cors(" , ")


def test_every_default_origin_is_listed_once():
  origins = settings(cors_origins_str="", frontend_url="http://f", backend_url="http://b").cors_origins
  assert len(origins) == len(set(origins)) == 9


# ----------------------------------------------------------------------------- directories


def test_the_documents_dir_comes_from_the_override_first(monkeypatch, tmp_path):
  monkeypatch.setenv("DOCUMENTS_DIR", str(tmp_path))
  assert cfg._get_user_documents_dir() == tmp_path / "FuncAssist"


def test_on_windows_the_documents_dir_is_under_the_user_profile(monkeypatch, tmp_path):
  from types import SimpleNamespace

  monkeypatch.delenv("DOCUMENTS_DIR", raising=False)
  monkeypatch.setenv("USERPROFILE", str(tmp_path))
  monkeypatch.setattr(cfg, "sys", SimpleNamespace(platform="win32"))
  assert cfg._get_user_documents_dir() == tmp_path / "Documents" / "FuncAssist"


def test_without_a_profile_or_on_other_systems_the_documents_dir_is_under_home(monkeypatch, tmp_path):
  from pathlib import Path
  from types import SimpleNamespace

  monkeypatch.delenv("DOCUMENTS_DIR", raising=False)
  monkeypatch.setenv("USERPROFILE", str(tmp_path))
  monkeypatch.setattr(cfg, "sys", SimpleNamespace(platform="linux"))
  assert cfg._get_user_documents_dir() == Path.home() / "Documents" / "FuncAssist"
  monkeypatch.setattr(cfg, "sys", SimpleNamespace(platform="win32"))
  monkeypatch.delenv("USERPROFILE")
  assert cfg._get_user_documents_dir() == Path.home() / "Documents" / "FuncAssist"


def test_the_knowledge_dir_prefers_data_dir_then_storage_path_then_the_default(monkeypatch):
  from pathlib import Path

  monkeypatch.delenv("KNOWLEDGE_DATA_DIR", raising=False)
  monkeypatch.delenv("KNOWLEDGE_STORAGE_PATH", raising=False)
  assert cfg._get_knowledge_dir() == cfg.ROOT_DIR / "knowledge_data"
  monkeypatch.setenv("KNOWLEDGE_STORAGE_PATH", " /srv/storage ")
  assert cfg._get_knowledge_dir() == Path("/srv/storage")
  monkeypatch.setenv("KNOWLEDGE_DATA_DIR", "/srv/data")
  assert cfg._get_knowledge_dir() == Path("/srv/data")


def test_a_blank_knowledge_override_is_ignored(monkeypatch):
  monkeypatch.setenv("KNOWLEDGE_DATA_DIR", "   ")
  monkeypatch.delenv("KNOWLEDGE_STORAGE_PATH", raising=False)
  assert cfg._get_knowledge_dir() == cfg.ROOT_DIR / "knowledge_data"


def test_the_local_directories_are_created_with_their_parents(monkeypatch, tmp_path):
  names = (
    "USER_DATA_DIR", "BIN_DIR", "SETTINGS_DIR", "CONNECTIONS_DIR", "CACHE_DIR", "HISTORY_DIR", "APP_TRANSCRIPTIONS_DIR",
    "ACTIVE_JOBS_DIR", "GENERATED_DIR", "USER_DOCUMENTS_DIR", "USER_TRANSCRIPTIONS_DIR", "USER_DRAFTS_DIR",
  )
  for name in names:
    monkeypatch.setattr(cfg, name, tmp_path / "deep" / "er" / name.lower())
  monkeypatch.setattr("app.features.transcription.ffmpeg_utils.ensure_ffmpeg_in_user_data", lambda: None)
  cfg.ensure_local_dirs()
  cfg.ensure_local_dirs()
  assert all((tmp_path / "deep" / "er" / name.lower()).is_dir() for name in names)
  drafts = tmp_path / "deep" / "er" / "user_drafts_dir"
  assert all((drafts / sub).is_dir() for sub in ("Mejoras", "Levantamiento", "Inventario"))


def test_a_failing_ffmpeg_setup_does_not_stop_the_start(monkeypatch, tmp_path):
  for name in (
    "USER_DATA_DIR", "BIN_DIR", "SETTINGS_DIR", "CONNECTIONS_DIR", "CACHE_DIR", "HISTORY_DIR", "APP_TRANSCRIPTIONS_DIR",
    "ACTIVE_JOBS_DIR", "GENERATED_DIR", "USER_DOCUMENTS_DIR", "USER_TRANSCRIPTIONS_DIR", "USER_DRAFTS_DIR",
  ):
    monkeypatch.setattr(cfg, name, tmp_path / name.lower())

  def broken():
    raise RuntimeError("no ffmpeg")

  monkeypatch.setattr("app.features.transcription.ffmpeg_utils.ensure_ffmpeg_in_user_data", broken)
  cfg.ensure_local_dirs()


# ----------------------------------------------------------------------------- database params


def test_the_knowledge_url_is_the_plain_database_url():
  assert settings(database_url="postgres://u@h/db").get_knowledge_db_url() == "postgres://u@h/db"
  assert settings(database_url=None).get_knowledge_db_url() is None


def test_database_params_are_parsed_from_the_url():
  params = settings(database_url="postgres://us:pw@dbhost:6000/mydb").get_database_params()
  assert params == {"host": "dbhost", "port": 6000, "user": "us", "password": "pw", "database": "mydb"}


def test_database_params_have_defaults_for_what_the_url_omits():
  params = settings(database_url="postgresql://dbhost").get_database_params()
  assert params == {"host": "dbhost", "port": 5432, "user": "", "password": "", "database": ""}


def test_without_a_url_the_database_params_are_the_defaults():
  assert settings(database_url=None).get_database_params() == {
    "host": "", "port": 5432, "user": "", "password": "", "database": ""
  }
