"""handle_grounded_errors: how failures of an endpoint are reported to the client."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.ai.errors import AIError
from app.api.middleware.error_handlers import handle_grounded_errors


def failing(error):
  @handle_grounded_errors
  def sync_endpoint():
    raise error

  @handle_grounded_errors
  async def async_endpoint():
    raise error

  return sync_endpoint, async_endpoint


async def caught(endpoint):
  """Run a sync or async endpoint and return the HTTPException it raises."""
  with pytest.raises(HTTPException) as info:
    result = endpoint()
    if hasattr(result, "__await__"):
      await result
  return info.value


@pytest.mark.asyncio
@pytest.mark.parametrize("which", [0, 1])
@pytest.mark.parametrize(
  "error, status, detail",
  [
    (ValueError("bad input"), 400, "bad input"),
    (KeyError("missing"), 404, "'missing'"),
    (RuntimeError("boom"), 502, "boom"),
    (AIError("rate_limit", "slow down"), 429, "slow down"),
    (AIError("auth_error", "bad key"), 401, "bad key"),
    (AIError("provider_down", "try later"), 502, "try later"),
  ],
)
async def test_each_failure_becomes_its_http_error(error, status, detail, which):
  raised = await caught(failing(error)[which])
  assert (raised.status_code, raised.detail) == (status, detail)


@pytest.mark.asyncio
@pytest.mark.parametrize("which", [0, 1])
async def test_an_http_exception_passes_through_untouched(which):
  original = HTTPException(status_code=418, detail="teapot", headers={"X-A": "1"})
  raised = await caught(failing(original)[which])
  assert raised is original


@pytest.mark.asyncio
@pytest.mark.parametrize("which", [0, 1])
async def test_the_original_failure_is_chained(which):
  error = ValueError("bad input")
  assert (await caught(failing(error)[which])).__cause__ is error


@pytest.mark.asyncio
@pytest.mark.parametrize("which", [0, 1])
async def test_a_retry_hint_becomes_a_whole_second_header(which):
  raised = await caught(failing(AIError("rate_limit", "slow down", retry_after=12.7))[which])
  assert raised.headers == {"Retry-After": "12"}


@pytest.mark.asyncio
@pytest.mark.parametrize("which", [0, 1])
async def test_no_retry_hint_means_no_header(which):
  assert (await caught(failing(AIError("rate_limit", "slow down"))[which])).headers is None
  assert (await caught(failing(AIError("rate_limit", "slow down", retry_after=0))[which])).headers is None


@pytest.mark.asyncio
async def test_a_successful_call_returns_its_result_and_keeps_the_name():
  @handle_grounded_errors
  def sync_endpoint(a, b=2):
    """doc"""
    return a + b

  @handle_grounded_errors
  async def async_endpoint(a, b=2):
    return a + b

  assert sync_endpoint(1, b=5) == 6
  assert await async_endpoint(1) == 3
  assert sync_endpoint.__name__ == "sync_endpoint" and sync_endpoint.__doc__ == "doc"
