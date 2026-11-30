"""The MCP endpoint external agents connect to (docs/SECURITY_MCP_EXTERNAL_AGENTS.md, M1 and M7).

JSON-RPC 2.0 over HTTP POST (MCP "streamable HTTP", answering with plain JSON). It serves only the read-only
tools marked for external use, limited to the caller's scopes and the classification ceiling of the client.

Checks, in order: the `Host` is the endpoint's own, the bearer token is valid (`mcp_auth`), a browser
`Origin` is one the client was approved for, then the call limits. Nothing here reads the session cookie.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from app.ai.logging import log_security_event
from app.ai.tools import registry as _registry  # noqa: F401  (registers the default tools)
from app.ai.tools.external import call_external_tool, external_tools_schema
from app.ai.tools.registry import ToolContext
from app.api.mcp_auth import get_mcp_principal
from app.core import mcp_limits as limits
from app.core import mcp_oauth
from app.core.mcp_access import Principal, sources_for_scopes
from app.core.settings import get_settings

SERVER_NAME = "funcassist"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, RATE_LIMITED = -32700, -32600, -32601, -32602, -32029

router = APIRouter(tags=["mcp"], include_in_schema=False)


def _rpc_error(request_id: Any, code: int, message: str, http_status: int = status.HTTP_200_OK) -> JSONResponse:
  return JSONResponse(
    status_code=http_status, content={"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
  )


def _rpc_result(request_id: Any, result: Dict[str, Any]) -> JSONResponse:
  return JSONResponse(content={"jsonrpc": "2.0", "id": request_id, "result": result})


def _alert_on_repeats(key: str, reason: str, principal: Optional[Principal] = None) -> None:
  if limits.denials.record(key):
    log_security_event(
      "mcp_alert", reason=reason, key=key, client=principal.client_id if principal else None,
      user=principal.user_id if principal else None, threshold=limits.ALERT_DENIALS,
    )


async def check_host(request: Request) -> None:
  """The request must be addressed to the endpoint's own host: a defence against DNS rebinding."""
  config = mcp_oauth.load_config(get_settings())
  if config is None:
    return  # unconfigured: the authentication dependency answers 404
  expected = urlparse(config.audience).netloc.lower()
  if request.headers.get("host", "").lower() != expected:
    log_security_event("mcp_request", decision="denied", reason="host_not_allowed")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Acceso no permitido.")


def _check_origin(request: Request, principal: Principal) -> None:
  """A request from a browser carries `Origin`; it must be one the administrator approved for this client."""
  origin = request.headers.get("origin")
  if origin is None:
    return  # not a browser: native and server-side clients send none
  if origin.rstrip("/") not in principal.allowed_origins:
    log_security_event("mcp_request", decision="denied", reason="origin_not_allowed", client=principal.client_id, user=principal.user_id)
    _alert_on_repeats(f"origin:{principal.client_id}", "origin_not_allowed", principal)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Acceso no permitido.")


async def _read_message(request: Request) -> Any:
  """The JSON body, or an error response. Bodies over the size cap are refused without being parsed."""
  declared = request.headers.get("content-length")
  if declared and declared.isdigit() and int(declared) > limits.MAX_BODY_BYTES:
    return _rpc_error(None, INVALID_REQUEST, "Solicitud demasiado grande.", status.HTTP_413_CONTENT_TOO_LARGE)
  body = await request.body()
  if len(body) > limits.MAX_BODY_BYTES:
    return _rpc_error(None, INVALID_REQUEST, "Solicitud demasiado grande.", status.HTTP_413_CONTENT_TOO_LARGE)
  try:
    return json.loads(body)
  except ValueError:
    return _rpc_error(None, PARSE_ERROR, "JSON no válido.", status.HTTP_400_BAD_REQUEST)


def _initialize(params: Dict[str, Any]) -> Dict[str, Any]:
  requested = params.get("protocolVersion")
  return {
    "protocolVersion": requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
    "capabilities": {"tools": {"listChanged": False}},
    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
  }


async def _call_tool(params: Dict[str, Any], principal: Principal) -> Dict[str, Any]:
  ctx = ToolContext(user_id=principal.user_id, allowed_sources=sources_for_scopes(principal.scopes))
  result = await call_external_tool(
    str(params.get("name", "")), params.get("arguments") or {}, ctx, principal.scopes, principal.ceiling,
    client_id=principal.client_id,
  )
  if result.decision in ("denied", "invalid", "blocked"):
    _alert_on_repeats(f"tool:{principal.client_id}:{principal.user_id}", result.reason, principal)
  return {"content": [{"type": "text", "text": result.text}], "isError": result.is_error}


async def _dispatch(message: Dict[str, Any], principal: Principal) -> Response:
  request_id, method = message.get("id"), message.get("method")
  params = message.get("params") if isinstance(message.get("params"), dict) else {}
  if "id" not in message:
    return Response(status_code=status.HTTP_202_ACCEPTED)  # a notification: no answer
  if method == "initialize":
    return _rpc_result(request_id, _initialize(params))
  if method == "ping":
    return _rpc_result(request_id, {})
  if method == "tools/list":
    return _rpc_result(request_id, {"tools": external_tools_schema(principal.scopes, principal.ceiling)})
  if method == "tools/call":
    if not isinstance(params.get("name"), str):
      return _rpc_error(request_id, INVALID_PARAMS, "Falta el nombre de la herramienta.")
    return _rpc_result(request_id, await _call_tool(params, principal))
  return _rpc_error(request_id, METHOD_NOT_FOUND, "Método no soportado.")


def _limit_reason(principal: Principal) -> Optional[str]:
  if not limits.client_calls.allow(principal.client_id):
    return "client_rate_limit"
  if not limits.user_calls.allow(f"{principal.client_id}:{principal.user_id}"):
    return "user_rate_limit"
  return None


@router.post("/mcp", dependencies=[Depends(check_host)])
async def mcp_post(request: Request, principal: Principal = Depends(get_mcp_principal)) -> Response:
  _check_origin(request, principal)
  reason = _limit_reason(principal)
  if reason:
    log_security_event("mcp_request", decision="denied", reason=reason, client=principal.client_id, user=principal.user_id)
    _alert_on_repeats(f"limit:{principal.client_id}:{principal.user_id}", reason, principal)
    return _rpc_error(None, RATE_LIMITED, "Demasiadas solicitudes.", status.HTTP_429_TOO_MANY_REQUESTS)
  message = await _read_message(request)
  if isinstance(message, Response):
    return message
  if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
    return _rpc_error(None, INVALID_REQUEST, "Solicitud JSON-RPC no válida (no se admiten lotes).", status.HTTP_400_BAD_REQUEST)
  with limits.user_concurrency.slot(f"{principal.client_id}:{principal.user_id}") as taken:
    if not taken:
      log_security_event("mcp_request", decision="denied", reason="concurrency", client=principal.client_id, user=principal.user_id)
      return _rpc_error(message.get("id"), RATE_LIMITED, "Demasiadas solicitudes simultáneas.", status.HTTP_429_TOO_MANY_REQUESTS)
    return await _dispatch(message, principal)


@router.get("/mcp", dependencies=[Depends(check_host)])
async def mcp_get() -> Response:
  """No server-initiated stream: clients that probe for one are told to use POST."""
  return Response(status_code=status.HTTP_405_METHOD_NOT_ALLOWED, headers={"Allow": "POST"})


@router.get("/.well-known/oauth-protected-resource")
async def protected_resource_metadata() -> Dict[str, Any]:
  config = mcp_oauth.load_config(get_settings())
  if config is None:
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No encontrado.")
  return mcp_oauth.protected_resource_metadata(config)
