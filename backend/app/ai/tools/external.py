"""Tools an external agent (an MCP client outside the application) may use, and how their results leave.

Phase 1 of docs/SECURITY_MCP_EXTERNAL_AGENTS.md (M4, M5, M6). Nothing here authenticates anyone: the caller
(the MCP endpoint, later) hands in a `ToolContext` that already holds the permissions of one user and the
scopes granted to one client.

- Deny by default: only tools marked `expose_external` are listed or callable, and only with their scope.
- Strict arguments: extra fields, wrong types and out-of-range values are rejected before the handler runs.
- Output protection: confidential content is blocked, personal data and secrets are sanitized, external
  content goes inside the untrusted envelope, and the response is capped and paginated.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any, Iterable

from app.ai.dlp import is_confidential, sanitize_text
from app.ai.injection import prepare_untrusted
from app.ai.logging import log_security_event
from app.ai.tools.registry import Tool, ToolContext, list_tools
from app.core.mcp_access import level_allowed

logger = logging.getLogger(__name__)

TOOL_TIMEOUT_S = 30.0
PAGE_CHARS = 6000
MAX_PAGE = 50
EXTERNAL_SOURCE = "external_tool"

PAGE_PROPERTY: dict[str, Any] = {
    "type": "integer",
    "minimum": 1,
    "maximum": MAX_PAGE,
    "description": "Página del resultado (empieza en 1)",
}

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "array": (list,),
    "object": (dict,),
}


@dataclass(frozen=True)
class ExternalResult:
    """What goes back to the external agent and what is recorded about the call."""

    text: str
    is_error: bool
    decision: str  # allowed | denied | invalid | blocked | error
    reason: str = ""
    bytes_returned: int = 0
    page: int = 1
    pages: int = 1


def external_tools(scopes: Iterable[str], ceiling: str) -> list[Tool]:
    """Tools marked for external use whose scope the client holds and whose data its ceiling allows.

    Everything else stays hidden."""
    granted = set(scopes)
    return [
        t for t in list_tools()
        if t.expose_external and t.external_scope in granted and level_allowed(ceiling, t.data_classification)
    ]


def external_tool(name: str, scopes: Iterable[str], ceiling: str) -> Tool | None:
    return next((t for t in external_tools(scopes, ceiling) if t.name == name), None)


def external_tools_schema(scopes: Iterable[str], ceiling: str) -> list[dict[str, Any]]:
    """MCP tool listing: name, description and the strict input schema, plus the pagination argument."""
    out = []
    for tool in external_tools(scopes, ceiling):
        schema = json.loads(json.dumps(tool.schema))
        schema.setdefault("type", "object")
        schema["properties"] = {**schema.get("properties", {}), "page": PAGE_PROPERTY}
        schema["additionalProperties"] = False
        out.append({"name": tool.name, "description": tool.description, "inputSchema": schema})
    return out


def validate_arguments(schema: dict[str, Any], args: Any) -> str | None:
    """The first problem found in `args` against `schema`, or None. Extra fields are always a problem."""
    return _check("argumentos", schema, args, strict_object=True)


def _check(path: str, schema: dict[str, Any], value: Any, *, strict_object: bool = False) -> str | None:
    expected = schema.get("type")
    if expected:
        types = _TYPES.get(expected, ())
        # bool is an int in Python, but a boolean is never a valid number.
        if not isinstance(value, types) or (isinstance(value, bool) and expected in ("integer", "number")):
            return f"{path}: se esperaba {expected}"
    if isinstance(value, str):
        return _check_string(path, schema, value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _check_number(path, schema, value)
    if isinstance(value, list):
        return _check_array(path, schema, value)
    if isinstance(value, dict):
        return _check_object(path, schema, value, strict_object)
    return None


def _check_string(path: str, schema: dict[str, Any], value: str) -> str | None:
    if len(value) > schema.get("maxLength", 10_000):
        return f"{path}: demasiado largo"
    if len(value) < schema.get("minLength", 0):
        return f"{path}: demasiado corto"
    if "enum" in schema and value not in schema["enum"]:
        return f"{path}: valor no permitido"
    return None


def _check_number(path: str, schema: dict[str, Any], value: float) -> str | None:
    if "minimum" in schema and value < schema["minimum"]:
        return f"{path}: por debajo del mínimo"
    if "maximum" in schema and value > schema["maximum"]:
        return f"{path}: por encima del máximo"
    return None


def _check_array(path: str, schema: dict[str, Any], value: list[Any]) -> str | None:
    if len(value) > schema.get("maxItems", 100):
        return f"{path}: demasiados elementos"
    item_schema = schema.get("items")
    if item_schema:
        for index, item in enumerate(value):
            problem = _check(f"{path}[{index}]", item_schema, item)
            if problem:
                return problem
    return None


def _check_object(path: str, schema: dict[str, Any], value: dict[str, Any], strict: bool) -> str | None:
    properties = schema.get("properties", {})
    if strict or schema.get("additionalProperties") is False:
        extra = sorted(str(k) for k in value if k not in properties)
        if extra:
            return f"{path}: campos no permitidos ({', '.join(extra)[:80]})"
    missing = [k for k in schema.get("required", []) if k not in value]
    if missing:
        return f"{path}: faltan campos ({', '.join(missing)})"
    for key, sub in properties.items():
        if key in value:
            problem = _check(f"{path}.{key}", sub, value[key])
            if problem:
                return problem
    return None


def protect_output(tool_name: str, text: str, page: int = 1) -> ExternalResult:
    """Everything a result goes through before it leaves: DLP, injection check, envelope, size cap.

    Confidential content blocks the whole response, wherever in it the marker is. The remaining text is
    sanitized (secrets and personal identifiers replaced), cut into pages and each page goes inside an
    envelope that tells the external model to treat it as data.
    """
    if is_confidential(text):
        return ExternalResult(
            "[Error]: El contenido está clasificado como confidencial y no puede entregarse a un agente externo.",
            True, "blocked", "confidential",
        )
    clean = sanitize_text(text)
    pages = max(1, -(-len(clean) // PAGE_CHARS))
    if page > pages:
        return ExternalResult(f"[Error]: La página {page} no existe; el resultado tiene {pages}.", True, "invalid", "page_out_of_range")
    chunk = clean[(page - 1) * PAGE_CHARS : page * PAGE_CHARS]
    body = prepare_untrusted(EXTERNAL_SOURCE, tool_name, chunk, max_chars=PAGE_CHARS + 16)
    footer = f"\n[página {page} de {pages}]" + (f" Pide page={page + 1} para continuar." if page < pages else "")
    out = body + footer
    return ExternalResult(out, False, "allowed", bytes_returned=len(out.encode("utf-8")), page=page, pages=pages)


def _fingerprint(args: Any) -> str:
    raw = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _audit(name: str, args: Any, ctx: ToolContext, client_id: str | None, result: ExternalResult) -> None:
    log_security_event(
        "external_tool_call", user=ctx.user_id, client=client_id, tool=name, args_hash=_fingerprint(args),
        decision=result.decision, reason=result.reason, bytes=result.bytes_returned,
    )


async def call_external_tool(
    name: str, arguments: Any, ctx: ToolContext, scopes: Iterable[str], ceiling: str, *, client_id: str | None = None
) -> ExternalResult:
    """Run one tool for an external agent and return a protected, audited result. Never raises."""
    result = await _run(name, arguments, ctx, scopes, ceiling)
    _audit(name, arguments, ctx, client_id, result)
    return result


async def _run(name: str, arguments: Any, ctx: ToolContext, scopes: Iterable[str], ceiling: str) -> ExternalResult:
    tool = external_tool(name, scopes, ceiling)
    if tool is None:
        # Same answer whether the tool does not exist, is not exposed or the scope is missing.
        return ExternalResult(f"[Error]: Herramienta '{str(name)[:64]}' no disponible.", True, "denied", "not_exposed")
    args = dict(arguments) if isinstance(arguments, dict) else arguments
    page = 1
    if isinstance(args, dict) and "page" in args:
        page = args.pop("page")
        problem = _check("page", PAGE_PROPERTY, page)
        if problem:
            return ExternalResult(f"[Error]: {problem}", True, "invalid", "bad_page")
    problem = validate_arguments(tool.schema, args)
    if problem:
        return ExternalResult(f"[Error]: {problem}", True, "invalid", "bad_arguments")
    try:
        raw = await asyncio.wait_for(tool.handler(args, ctx), timeout=TOOL_TIMEOUT_S)
    except Exception:  # the text of an unexpected exception is never returned to a third party
        logger.warning("External tool %s failed", name, exc_info=True)
        return ExternalResult(f"[Error]: La herramienta '{name}' falló.", True, "error", "handler_failed")
    text = str(raw)
    if text.startswith("[Error"):
        return ExternalResult(text, True, "error", "tool_error")
    return protect_output(name, text, page)
