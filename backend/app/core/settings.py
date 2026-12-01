import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Prevent LiteLLM from attempting synchronous remote fetches during startup/imports
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

ROOT_DIR = Path(__file__).resolve().parents[3]

# Ensure environment variables from repo .env are loaded into os.environ
load_dotenv(ROOT_DIR / ".env")


# The master key and salt come from a secret file (Docker secrets, a file rendered by a
# KMS / Vault agent) instead of a plain environment variable.
_SECRET_FILE_VARS = ("SECRET_KEY", "PBKDF2_SALT")


def _read_secret_file(variable: str, file_path: str) -> str:
  """Contents of a secret file, refusing an unreadable or empty one."""
  try:
    value = Path(file_path).read_text(encoding="utf-8").strip()
  except OSError as exc:
    raise RuntimeError(f"{variable} apunta a un archivo ilegible: {file_path}") from exc
  if not value:
    raise RuntimeError(f"{variable} apunta a un archivo vacio: {file_path}")
  return value


def _load_secret_files() -> None:
  for name in _SECRET_FILE_VARS:
    file_path = os.getenv(f"{name}_FILE")
    if file_path:
      os.environ[name] = _read_secret_file(f"{name}_FILE", file_path)


_load_secret_files()


def _url_from_password_file() -> str | None:
  """Build the database URL from DATABASE_* variables and a password file, when one is configured."""
  password_file = os.getenv("DATABASE_PASSWORD_FILE")
  if not password_file:
    return None
  from urllib.parse import quote

  password = _read_secret_file("DATABASE_PASSWORD_FILE", password_file)
  host = os.getenv("DATABASE_HOST", "db")
  port = os.getenv("DATABASE_PORT", "5432")
  user = quote(os.getenv("DATABASE_USER", "funcassist"), safe="")
  name = quote(os.getenv("DATABASE_NAME", "funcassist"), safe="")
  return f"postgresql://{user}:{quote(password, safe='')}@{host}:{port}/{name}"


def _with_psycopg_dialect(url: str) -> str:
  """Rewrite a plain PostgreSQL URL to the psycopg dialect SQLAlchemy needs."""
  for scheme in ("postgresql://", "postgres://"):
    if url.startswith(scheme):
      return "postgresql+psycopg://" + url[len(scheme):]
  return url


_DEFAULT_CORS_ORIGINS = (
  "http://localhost:5173",
  "http://127.0.0.1:5173",
  "http://localhost:6728",
  "http://127.0.0.1:6728",
  "http://tauri.localhost",
  "https://tauri.localhost",
  "tauri://localhost",
)


def _listed_origins(raw: str) -> set[str]:
  """Origins of a comma separated list, trimmed and without trailing slashes."""
  cleaned = (origin.strip().rstrip("/") for origin in raw.split(","))
  return {origin for origin in cleaned if origin}


def _get_user_data_dir() -> Path:
  """
  Returns the base storage directory for server-local cached data/models.
  Precedence: DATA_DIR env var > project repo root / 'data'.
  """
  env_override = os.getenv("DATA_DIR")
  if env_override:
    return Path(env_override)

  return ROOT_DIR / "data"


def _get_user_documents_dir() -> Path:
  """
  Returns the user's Documents folder under 'FuncAssist'.
  Precedence: DOCUMENTS_DIR env var > OS Documents / 'FuncAssist'.
  """
  folder_name = "FuncAssist"

  env_override = os.getenv("DOCUMENTS_DIR")
  if env_override:
    return Path(env_override) / folder_name

  if sys.platform == "win32":
    user_profile = os.getenv("USERPROFILE")
    if user_profile:
      return Path(user_profile) / "Documents" / folder_name

  return Path.home() / "Documents" / folder_name


def _get_knowledge_dir() -> Path:
  """
  Returns the storage directory for Knowledge Base documents / volume mount.
  Precedence: KNOWLEDGE_DATA_DIR env var > KNOWLEDGE_STORAGE_PATH env var > ROOT_DIR / 'knowledge_data'.
  """
  env_override = os.getenv("KNOWLEDGE_DATA_DIR") or os.getenv("KNOWLEDGE_STORAGE_PATH")
  if env_override and env_override.strip():
    return Path(env_override.strip())
  return ROOT_DIR / "knowledge_data"


# Primary path constants
USER_DATA_DIR = _get_user_data_dir()
KNOWLEDGE_DATA_DIR = _get_knowledge_dir()
BIN_DIR = USER_DATA_DIR / "bin"
SETTINGS_DIR = USER_DATA_DIR / "settings"
CONNECTIONS_DIR = USER_DATA_DIR / "connections"
CACHE_DIR = USER_DATA_DIR / "cache"
HISTORY_DIR = USER_DATA_DIR / "history"
GENERATED_DIR = USER_DATA_DIR / "generated"
GENERATED_INDEX_FILE = GENERATED_DIR / "generated_index.json"

# App-internal state paths (active jobs, local index)
APP_TRANSCRIPTIONS_DIR = USER_DATA_DIR / "transcriptions"
ACTIVE_JOBS_DIR = APP_TRANSCRIPTIONS_DIR / "active_jobs"
TRANSCRIPTIONS_INDEX_FILE = APP_TRANSCRIPTIONS_DIR / "transcriptions_index.json"

# Accessible user documents paths
USER_DOCUMENTS_DIR = _get_user_documents_dir()
USER_TRANSCRIPTIONS_DIR = USER_DOCUMENTS_DIR / "Transcripciones"
USER_DRAFTS_DIR = USER_DOCUMENTS_DIR / "Borradores"


class Settings(BaseSettings):
  model_config = SettingsConfigDict(
    env_file=str(ROOT_DIR / ".env"),
    env_file_encoding="utf-8",
    extra="ignore",
  )

  host: str = Field(default="127.0.0.1", validation_alias="HOST")
  port: int = Field(default=8000, validation_alias="PORT")
  frontend_url: str = Field(default="http://127.0.0.1:5173", validation_alias="FRONTEND_URL")
  backend_url: str = Field(default="http://127.0.0.1:8000", validation_alias="BACKEND_URL")
  secret_key: str | None = Field(default=None, validation_alias="SECRET_KEY")
  pbkdf2_salt: str | None = Field(default=None, validation_alias="PBKDF2_SALT")
  session_cookie_name: str = Field(default="funcassist_session", validation_alias="SESSION_COOKIE_NAME")
  session_cookie_secure: bool = Field(default=True, validation_alias="SESSION_COOKIE_SECURE")

  jira_client_id: str = ""
  jira_client_secret: str = ""
  jira_redirect_uri: str = "http://127.0.0.1:6728/api/integrations/jira/callback"
  jira_oauth_extra_scopes: str = ""

  cors_origins_str: str = ""

  # MCP endpoint for external agents (docs/SECURITY_MCP_EXTERNAL_AGENTS.md). Tokens come from an identity
  # provider; FuncAssist only validates them. The endpoint also needs the administrator's switch.
  mcp_oauth_issuer: str = Field(default="", validation_alias="MCP_OAUTH_ISSUER")
  mcp_oauth_jwks_url: str = Field(default="", validation_alias="MCP_OAUTH_JWKS_URL")
  mcp_oauth_audience: str = Field(default="", validation_alias="MCP_OAUTH_AUDIENCE")
  mcp_oauth_audience_claim: str = Field(default="", validation_alias="MCP_OAUTH_AUDIENCE_CLAIM")
  mcp_oauth_user_claim: str = Field(default="preferred_username", validation_alias="MCP_OAUTH_USER_CLAIM")
  mcp_oauth_client_claim: str = Field(default="azp", validation_alias="MCP_OAUTH_CLIENT_CLAIM")

  # Database Connection
  database_url: str | None = None

  # Valkey shared cache (Redis protocol)
  valkey_url: str | None = Field(default=None, validation_alias="VALKEY_URL")

  # Knowledge Base Volume Mount Directory
  knowledge_data_dir: str | None = Field(default=None, validation_alias="KNOWLEDGE_DATA_DIR")

  def get_database_url(self, for_sqlalchemy: bool = False) -> str | None:
    """Return configured PostgreSQL connection URL.
    
    If for_sqlalchemy is True, ensures the URL dialect is postgresql+psycopg://.
    """
    url = self.database_url or os.getenv("DATABASE_URL") or _url_from_password_file()
    clean_url = url.strip() if url else ""
    if not clean_url:
      return None
    return _with_psycopg_dialect(clean_url) if for_sqlalchemy else clean_url

  def get_knowledge_db_url(self) -> str | None:
    return self.get_database_url(for_sqlalchemy=False)

  def get_database_params(self) -> dict[str, Any]:
    """Parse connection parameters from database_url if needed."""
    from urllib.parse import urlparse
    parsed = urlparse(self.get_database_url() or "")
    return {
      "host": parsed.hostname or "",
      "port": parsed.port or 5432,
      "user": parsed.username or "",
      "password": parsed.password or "",
      "database": parsed.path.lstrip("/"),
    }

  def get_knowledge_db_params(self) -> dict[str, Any]:
    return self.get_database_params()

  @property
  def pmqa_frontend_url(self) -> str:
    return self.fa_frontend_url

  @property
  def pmqa_backend_url(self) -> str:
    return self.fa_backend_url

  @property
  def pmqa_port(self) -> int:
    return self.fa_port

  @property
  def cors_origins(self) -> list[str]:
    if self.cors_origins_str.strip() == "*":
      return ["*"]
    origins = {
      self.frontend_url.rstrip("/"),
      self.backend_url.rstrip("/"),
      *_DEFAULT_CORS_ORIGINS,
      *_listed_origins(self.cors_origins_str),
    }
    return [origin for origin in origins if origin]


@lru_cache
def get_settings() -> Settings:
  return Settings()


def ensure_local_dirs() -> None:
  for path in (
    USER_DATA_DIR,
    BIN_DIR,
    SETTINGS_DIR,
    CONNECTIONS_DIR,
    CACHE_DIR,
    HISTORY_DIR,
    APP_TRANSCRIPTIONS_DIR,
    ACTIVE_JOBS_DIR,
    GENERATED_DIR,
    USER_DOCUMENTS_DIR,
    USER_TRANSCRIPTIONS_DIR,
    USER_DRAFTS_DIR,
    USER_DRAFTS_DIR / "Mejoras",
    USER_DRAFTS_DIR / "Levantamiento",
    USER_DRAFTS_DIR / "Inventario",
  ):
    path.mkdir(parents=True, exist_ok=True)

  try:
    from app.features.transcription.ffmpeg_utils import ensure_ffmpeg_in_user_data
    ensure_ffmpeg_in_user_data()
  except Exception:
    pass
