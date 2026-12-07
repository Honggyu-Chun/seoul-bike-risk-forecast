"""Live model API must survive the 2026-12-05 state-file lock and restart itself when the feed dies."""
import json
import os
import threading

import pytest

from cycleon.live_api import bridge as bridge_module
from cycleon.live_api import host


class FakeStop:
    """Stop flag whose wait() never sleeps; set after a fixed number of waits."""

    def __init__(self, waits_before_stop):
        self.remaining = waits_before_stop

    def is_set(self):
        return self.remaining <= 0

    def wait(self, seconds):
        self.remaining -= 1
        return self.is_set()


def make_feed(tmp_path, waits_before_stop):
    feed = host.HourlyFeed.__new__(host.HourlyFeed)
    feed.bridge = type("Bridge", (), {})()
    feed.bridge.stop = FakeStop(waits_before_stop)
    feed.bridge.state = {"status": "ready", "last_error": None}
    feed.work = tmp_path
    feed.healthy_at = 0.0
    return feed


def events(tmp_path):
    path = tmp_path / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def locked_replace(failures):
    real = os.replace
    calls = {"n": 0}

    def replace(src, dst):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise PermissionError(13, "The process cannot access the file")
        return real(src, dst)

    return replace, calls


def test_write_retries_transient_lock(tmp_path, monkeypatch):
    replace, calls = locked_replace(failures=3)
    monkeypatch.setattr(bridge_module.os, "replace", replace)
    target = tmp_path / "state.json"
    bridge_module.write(target, {"status": "ready"}, pause=lambda s: None)
    assert json.loads(target.read_text(encoding="utf-8")) == {"status": "ready"}
    assert calls["n"] == 4
    assert list(tmp_path.glob("*.tmp")) == []


def test_write_gives_up_after_attempts_without_leaving_temp(tmp_path, monkeypatch):
    replace, _ = locked_replace(failures=10**6)
    monkeypatch.setattr(bridge_module.os, "replace", replace)
    with pytest.raises(PermissionError):
        bridge_module.write(tmp_path / "state.json", {"a": 1}, attempts=3, pause=lambda s: None)
    assert list(tmp_path.glob("*.tmp")) == []


def test_feed_loop_survives_when_error_report_also_fails(tmp_path, monkeypatch):
    """Exact 12/05 sequence: tick fails on the state write, then the handler's own write fails."""
    feed = make_feed(tmp_path, waits_before_stop=3)
    ticks = {"n": 0}

    def tick():
        ticks["n"] += 1
        raise PermissionError(13, "state.json locked")

    def failing_write(path, value):
        raise PermissionError(13, "state.json locked")

    feed.tick = tick
    monkeypatch.setattr(host, "write", failing_write)
    feed.run()  # must return normally instead of ending the thread with an exception
    assert ticks["n"] == 3
    assert [e["event"] for e in events(tmp_path)] == ["feed_error"] * 3
    assert feed.bridge.state["last_error"] == "PermissionError"


def test_feed_recovers_after_failures_and_marks_healthy(tmp_path, monkeypatch):
    feed = make_feed(tmp_path, waits_before_stop=3)
    outcomes = iter([PermissionError(13, "locked"), None, None])

    def tick():
        outcome = next(outcomes)
        if outcome:
            raise outcome

    feed.tick = tick
    monkeypatch.setattr(host, "write", lambda path, value: None)
    feed.run()
    assert feed.healthy_at > 0.0


def test_watchdog_reason():
    feed = type("Feed", (), {"healthy_at": 1000.0})()
    alive = type("Worker", (), {"is_alive": lambda self: True})()
    dead = type("Worker", (), {"is_alive": lambda self: False})()
    assert host.watchdog_reason(feed, dead, clock=lambda: 1000.0) == "feed_thread_stopped"
    assert host.watchdog_reason(feed, alive, clock=lambda: 1000.0 + host.FEED_STALL_SECONDS + 1) == "feed_stalled"
    assert host.watchdog_reason(feed, alive, clock=lambda: 1000.0 + host.FEED_STALL_SECONDS - 1) is None


def test_watchdog_exits_process_when_feed_thread_died(tmp_path):
    feed = make_feed(tmp_path, waits_before_stop=10)
    worker = threading.Thread(target=lambda: None)
    worker.start()
    worker.join()
    codes = []
    host.watch_feed(feed, worker, exit=codes.append)
    assert codes == [host.WATCHDOG_EXIT_CODE]
    assert [e["event"] for e in events(tmp_path)] == ["watchdog_exit"]
    assert events(tmp_path)[0]["reason"] == "feed_thread_stopped"


def test_restart_request_waits_for_safe_minute_while_serving(tmp_path):
    from datetime import datetime, timezone
    feed = make_feed(tmp_path, waits_before_stop=1)
    (tmp_path / host.RESTART_REQUEST_FILE).write_text("", encoding="utf-8")
    at = lambda minute: datetime(2026, 12, 7, 2, minute, tzinfo=timezone.utc)
    assert not host.restart_allowed(feed, at(58))  # would miss the next base receipt
    assert not host.restart_allowed(feed, at(5))
    assert host.restart_allowed(feed, at(45))
    feed.bridge.state["status"] = "not_ready"
    assert host.restart_allowed(feed, at(58))  # nothing served, nothing to lose


def test_restart_request_exits_with_restart_code_and_consumes_file(tmp_path, monkeypatch):
    feed = make_feed(tmp_path, waits_before_stop=10)
    feed.bridge.state["status"] = "not_ready"
    feed.healthy_at = 45.0
    monkeypatch.setattr(host.time, "monotonic", lambda: 50.0)
    (tmp_path / host.RESTART_REQUEST_FILE).write_text("", encoding="utf-8")
    alive = type("Worker", (), {"is_alive": lambda self: True})()
    codes = []
    host.watch_feed(feed, alive, exit=codes.append)
    assert codes == [host.RESTART_EXIT_CODE]
    assert not (tmp_path / host.RESTART_REQUEST_FILE).exists()
    assert events(tmp_path)[0]["reason"] == "restart_requested"


def test_watchdog_stays_quiet_on_healthy_feed_and_stops_with_service(tmp_path, monkeypatch):
    feed = make_feed(tmp_path, waits_before_stop=3)
    monkeypatch.setattr(host.time, "monotonic", lambda: 50.0)
    feed.healthy_at = 45.0
    alive = type("Worker", (), {"is_alive": lambda self: True})()
    codes = []
    host.watch_feed(feed, alive, exit=codes.append)
    assert codes == []
    assert events(tmp_path) == []
