import inspect
from functools import wraps
from typing import Any, Callable
from fastapi import HTTPException
from app.ai.errors import AIError

_AI_STATUS = {"rate_limit": 429, "auth_error": 401}


def _ai_http_error(exc: AIError) -> HTTPException:
    headers = {"Retry-After": str(int(exc.retry_after))} if exc.retry_after else None
    return HTTPException(status_code=_AI_STATUS.get(exc.code, 502), detail=exc.user_message, headers=headers)


def _http_error(exc: Exception) -> HTTPException:
    """The HTTP error a failure of an endpoint is reported as."""
    if isinstance(exc, AIError):
        return _ai_http_error(exc)
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail=str(exc))
    return HTTPException(status_code=502, detail=str(exc))


def handle_grounded_errors(func: Callable) -> Callable:
    if inspect.iscoroutinefunction(func):
        @wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return await func(*args, **kwargs)
            except HTTPException:
                raise
            except Exception as exc:
                raise _http_error(exc) from exc

        return async_wrapper

    @wraps(func)
    def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except HTTPException:
            raise
        except Exception as exc:
            raise _http_error(exc) from exc

    return sync_wrapper
