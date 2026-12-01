"""Limits on the MCP endpoint and alerts on repeated refusals (M7).

Counters live in this process: with several workers each one counts its own calls, so the effective
limit is the configured one times the number of workers. Good enough for a private network deployment.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from contextlib import contextmanager
from typing import Callable, Deque, Dict, Iterator

MAX_BODY_BYTES = 64 * 1024
USER_CALLS_PER_MINUTE = 60
CLIENT_CALLS_PER_MINUTE = 240
USER_CONCURRENT_CALLS = 4
ALERT_DENIALS = 5
ALERT_WINDOW_S = 300.0

Clock = Callable[[], float]


class SlidingWindow:
  """At most `limit` events per key in the last `window` seconds."""

  def __init__(self, limit: int, window: float = 60.0, clock: Clock = time.monotonic) -> None:
    self.limit, self.window, self._clock = limit, window, clock
    self._events: Dict[str, Deque[float]] = defaultdict(deque)

  def allow(self, key: str) -> bool:
    """Count one event for `key`; False (and not counted) when the limit is reached."""
    now = self._clock()
    events = self._events[key]
    while events and now - events[0] >= self.window:
      events.popleft()
    if len(events) >= self.limit:
      return False
    events.append(now)
    return True

  def forget_idle(self) -> None:
    """Drop keys with no recent events, so the table does not grow with every caller ever seen."""
    now = self._clock()
    for key in [k for k, e in self._events.items() if not e or now - e[-1] >= self.window]:
      del self._events[key]


class ConcurrencyGate:
  """At most `limit` calls in flight per key."""

  def __init__(self, limit: int) -> None:
    self.limit = limit
    self._active: Dict[str, int] = defaultdict(int)

  @contextmanager
  def slot(self, key: str) -> Iterator[bool]:
    """Yields True when a slot was taken (and releases it afterwards), False when `key` is at its limit."""
    if self._active[key] >= self.limit:
      yield False
      return
    self._active[key] += 1
    try:
      yield True
    finally:
      self._active[key] -= 1
      if self._active[key] <= 0:
        del self._active[key]


class DenialAlerts:
  """Tells when one key has been refused `threshold` times within `window` seconds (once per burst)."""

  def __init__(self, threshold: int = ALERT_DENIALS, window: float = ALERT_WINDOW_S, clock: Clock = time.monotonic) -> None:
    self.threshold, self.window, self._clock = threshold, window, clock
    self._events: Dict[str, Deque[float]] = defaultdict(deque)

  def record(self, key: str) -> bool:
    """True exactly when this refusal makes the count reach the threshold."""
    now = self._clock()
    events = self._events[key]
    while events and now - events[0] >= self.window:
      events.popleft()
    events.append(now)
    if len(events) == self.threshold:
      return True
    return False


user_calls = SlidingWindow(USER_CALLS_PER_MINUTE)
client_calls = SlidingWindow(CLIENT_CALLS_PER_MINUTE)
user_concurrency = ConcurrencyGate(USER_CONCURRENT_CALLS)
denials = DenialAlerts()
