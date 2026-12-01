
import os

# Prevent LiteLLM from attempting synchronous remote fetches during startup/imports
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")


from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.ai.templates import ensure_ai_files
from app.api import mcp_endpoint
from app.api.me import router as me_router
from app.api.router import api_router
from app.api.settings import health_router
from app.context.knowledge import ensure_knowledge_dirs
from app.core.settings import ROOT_DIR, ensure_local_dirs, get_settings

FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
  import asyncio
  from app.core.index_refresher import run_index_refresher

  ensure_local_dirs()
  from app.context.knowledge_migration import migrate_knowledge_if_needed
  from app.db.database import init_db

  await init_db()
  from app.core.redis import close_redis_client, init_redis
  await init_redis()
  from app.core.integration_migration import migrate_integrations_schema_if_needed
  migrate_integrations_schema_if_needed()
  from app.core.chat_history_migration import migrate_chat_history_summary_if_needed
  migrate_chat_history_summary_if_needed()
  from app.core.transcription_migration import migrate_transcriptions_if_needed
  migrate_transcriptions_if_needed()
  migrate_knowledge_if_needed()
  ensure_knowledge_dirs()
  ensure_ai_files()

  from app.features.transcription.jobs import job_manager
  await job_manager.recover_interrupted_jobs()
  job_manager.start_maintenance()

  refresher_task = asyncio.create_task(run_index_refresher())
  try:
    yield
  finally:
    await job_manager.shutdown()
    refresher_task.cancel()
    try:
      await refresher_task
    except (asyncio.CancelledError, Exception):
      pass
    await close_redis_client()


TAGS_METADATA = [
    {"name": "auth", "description": "Autenticación de usuarios y solicitudes de acceso."},
    {"name": "user", "description": "Perfil de usuario y administración de usuarios."},
    {"name": "me-configuration", "description": "Preferencias de usuario, credenciales BYOK e integraciones personales."},
    {"name": "chat", "description": "Sesiones de chat y mensajes interactivos."},
    {"name": "document-agent", "description": "Agente conversacional y generación de documentos."},
    {"name": "pm-features", "description": "Herramientas de IA para Product Managers (Standup, PRD, etc.)."},
    {"name": "qa-features", "description": "Herramientas de IA para Aseguramiento de Calidad (QA)."},
    {"name": "doc-features", "description": "Generación de documentos funcionales (Mejoras, Inventario, Levantamiento)."},
    {"name": "drafts", "description": "Gestión de borradores de documentos."},
    {"name": "history", "description": "Historial de generación de artefactos y documentos."},
    {"name": "knowledge", "description": "Base de conocimientos y recuperación RAG."},
    {"name": "transcription", "description": "Transcripción de audio y progreso en tiempo real."},
    {"name": "integrations", "description": "Integraciones externas (Jira, GitHub, GitLab)."},
    {"name": "ai-settings", "description": "Catálogo de modelos y configuración de enrutamiento IA."},
    {"name": "ai-management", "description": "Gestión de modelos locales (Ollama, Whisper, Built-in)."},
    {"name": "ai-templates", "description": "Plantillas de prompts, rúbricas y logs de IA."},
    {"name": "templates", "description": "Gestión de plantillas de documentos."},
    {"name": "settings", "description": "Configuraciones globales del sistema y base de datos."},
    {"name": "health", "description": "Monitoreo y estado de salud de la aplicación."},
]


_SWAGGER_PARAMETERS = {"persistAuthorization": True}
_LOCAL_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"
_CORS_RULES = {"allow_credentials": True, "allow_methods": ["*"], "allow_headers": ["*"]}


def _require_setting(configured: str | None, variable: str) -> None:
  """Stop the start-up when a required secret is neither configured nor in the environment."""
  value = configured or os.getenv(variable)
  if not value or not value.strip():
    raise RuntimeError(f"{variable} environment variable is required to start the application")


def _spa_response(full_path: str) -> FileResponse:
  """Serve a built frontend file, or its index so client side routes resolve."""
  if full_path == "api" or full_path.startswith("api/"):
    raise HTTPException(status_code=404, detail="Not Found")
  candidate = FRONTEND_DIST / full_path
  if full_path and candidate.is_file():
    return FileResponse(candidate)
  return FileResponse(FRONTEND_DIST / "index.html")


def _mount_frontend(app: FastAPI) -> None:
  """Serve the built frontend, when there is one, from the same origin as the API."""
  if not (FRONTEND_DIST / "index.html").exists():
    return
  assets_dir = FRONTEND_DIST / "assets"
  if assets_dir.is_dir():
    app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

  @app.get("/{full_path:path}", include_in_schema=False)
  async def serve_spa(full_path: str = ""):
    return _spa_response(full_path)


def create_app() -> FastAPI:
  settings = get_settings()
  _require_setting(settings.secret_key, "SECRET_KEY")
  _require_setting(settings.pbkdf2_salt, "PBKDF2_SALT")

  app = FastAPI(
    title="FuncAssist API",
    description="FuncAssist - Functional Analysis & Requirements Assistant.",
    version="0.8.3",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_tags=TAGS_METADATA,
    swagger_ui_parameters=_SWAGGER_PARAMETERS,
  )

  app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_origin_regex=_LOCAL_ORIGIN_REGEX, **_CORS_RULES)

  app.include_router(health_router)
  app.include_router(me_router, prefix="/v1/me", include_in_schema=False)
  app.include_router(api_router)
  app.include_router(mcp_endpoint.router)

  _mount_frontend(app)
  return app


app = create_app()
