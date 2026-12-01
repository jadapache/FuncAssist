"""Rate, concurrency and denial-alert limits of the MCP endpoint."""

from app.core import mcp_limits as lim


class Clock:
  def __init__(self):
    self.now = 0.0

  def __call__(self):
    return self.now


def test_sliding_window_counts_per_key_and_recovers():
  clock = Clock()
  w = lim.SlidingWindow(2, 60, clock)
  assert w.allow("a") and w.allow("a") and not w.allow("a")
  assert w.allow("b")
  clock.now = 59
  assert not w.allow("a")  # a refused call is not counted, but the window is still full
  clock.now = 60
  assert w.allow("a")


def test_idle_keys_are_forgotten():
  clock = Clock()
  w = lim.SlidingWindow(5, 10, clock)
  w.allow("old")
  clock.now = 5
  w.allow("recent")
  clock.now = 12
  w.forget_idle()
  assert list(w._events) == ["recent"]


def test_concurrency_gate_releases_slots():
  gate = lim.ConcurrencyGate(1)
  with gate.slot("u") as first:
    assert first is True
    with gate.slot("u") as second:
      assert second is False
    with gate.slot("other") as other:
      assert other is True
  with gate.slot("u") as again:
    assert again is True
  assert gate._active == {}


def test_a_slot_is_released_when_the_call_fails():
  gate = lim.ConcurrencyGate(1)
  try:
    with gate.slot("u"):
      raise RuntimeError("boom")
  except RuntimeError:
    pass
  with gate.slot("u") as ok:
    assert ok is True


def test_denial_alert_fires_once_per_burst():
  clock = Clock()
  alerts = lim.DenialAlerts(3, 100, clock)
  assert [alerts.record("c") for _ in range(5)] == [False, False, True, False, False]
  assert alerts.record("other") is False
  clock.now = 500
  assert [alerts.record("c") for _ in range(3)] == [False, False, True]


def test_defaults_are_wired():
  assert lim.user_calls.limit == lim.USER_CALLS_PER_MINUTE and lim.client_calls.limit == lim.CLIENT_CALLS_PER_MINUTE
  assert lim.user_concurrency.limit == lim.USER_CONCURRENT_CALLS and lim.denials.threshold == lim.ALERT_DENIALS
