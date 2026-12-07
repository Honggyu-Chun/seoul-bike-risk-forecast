"""Run the authenticated live probability API on the research desktop."""
from __future__ import annotations
import argparse
from contextlib import asynccontextmanager
from datetime import timedelta
import msvcrt
import os
from pathlib import Path
import shutil
import socket
import threading
import time
import uvicorn

from cycleon.collectors import CollectionError
from cycleon.common import private_values
from cycleon.store import BudgetExceeded
from team_model.service import create_app, hour
from .acquisition import audit, get_weather, now, save_frame
from .bridge import LiveBridge, write
from .forecasts import ONE, issue, slot
from .history import fetch_hour
from .latest_inventory import fetch_latest


class HourlyFeed:
    def __init__(self, bridge):
        self.bridge = bridge
        self.work = bridge.work
        self.next_inventory = 0
        self.inventory_retry_at = 0
        self.next_map_check = 0
        self.map_stock = None
        self.next_history = 0
        self.next_weather = 0
        # Monotonic time of the last tick that finished without an exception (read by the watchdog).
        self.healthy_at = time.monotonic()

    def tick(self):
        at = now()
        base = hour(at)
        following = base + ONE
        folder = slot(self.work, following)
        folder.mkdir(parents=True, exist_ok=True)
        current = slot(self.work, base)
        # The producer may have already published during startup. Never reissue it.
        if base <= at < base + timedelta(minutes=5) and (current / "inventory.json").exists():
            issue(self.work, base)
        remaining = (following - at).total_seconds()
        frozen = (folder / "inventory.json").exists()
        due = time.monotonic()
        # Once captured, keep the input for this base immutable until the clock rolls over.
        received = False
        if (not frozen and due >= self.inventory_retry_at
                and (due >= self.next_inventory or 40 < remaining <= 105)):
            if shutil.disk_usage(self.work).free < 20 * 2**30:
                raise RuntimeError("disk_below_20GiB")
            try:
                capture = self.bridge.client.inventory()
            except (CollectionError, BudgetExceeded) as error:
                # Serving the frozen hourly input does not need another inventory fetch.
                self.inventory_retry_at = time.monotonic() + (60 if isinstance(error, BudgetExceeded) else 10)
                self.bridge.state["last_error"] = str(error)
                audit(self.work, "inventory_unavailable", error=str(error))
            else:
                self.bridge.verify_catalogue(capture)
                self.bridge.latest_capture = capture
                self.bridge.capture_count += 1
                if 0 < (following - now()).total_seconds() <= 125:
                    save_frame(self.work, self.bridge, capture, folder / "inventory.json", following)
                self.next_inventory = time.monotonic() + max(1, 60 - capture["elapsed_seconds"])
                self.bridge.state.update(captures=self.bridge.capture_count, last_success_at=now().isoformat(), last_error=None)
                received = True
                self.map_stock = None
        if self.bridge.state.get("last_error") == "transport_error" and self.bridge.accepted and due >= self.next_map_check:
            self.next_map_check = time.monotonic() + 60
            try:
                self.map_stock = fetch_latest(self.bridge.accepted)
            except (OSError, ValueError, KeyError, TypeError, CollectionError) as error:
                audit(self.work, "official_map_unavailable", error=type(error).__name__)
            else:
                received = True
                audit(self.work, "latest_inventory_fallback", source=self.map_stock["source"], received_at=self.map_stock["received_at"],
                      matched=len(self.map_stock["values"]), sha256=self.map_stock["sha256"])
        published = self.bridge.service.read_published()
        publish_base = hour(now())
        # A slow request can cross the hour and publish C before the hourly issuer runs.
        issued_since_publish = (published.weather_loaded_base != publish_base
                                and (slot(self.work, publish_base) / "issue.json").is_file())
        if self.bridge.latest_capture and (received or published.base_at != publish_base
                                           or issued_since_publish):
            self.bridge.refresh_snapshot(self.map_stock)
        state, model_routes = self.bridge.service.diagnostics()
        self.bridge.state.update(primary_live_enabled=state["data"]["primary_weather_routes_enabled"],
            model_routes=model_routes,
            primary_prediction_count=state["data"]["primary_prediction_count"], updated_at=now().isoformat(),
            status=state["status"])
        write(self.work / "state.json", self.bridge.state)
        if 150 < remaining <= 1800 and due >= self.next_weather:
            get_weather(self.work, following, folder)
            self.next_weather = time.monotonic() + 60
        if remaining > 240 and due >= self.next_history and not self.bridge.state.get("last_error"):
            # Incremental cold start. Reserve time for live inventory every minute.
            root = self.work / "official_history"
            root.mkdir(exist_ok=True)
            end = time.monotonic() + 14
            for lag in range(168, 0, -1):
                past = following - lag * ONE
                if (slot(self.work, past) / "inventory.json").exists():
                    continue
                fetch_hour(root, self.bridge.client, self.bridge, past)
                if time.monotonic() >= end:
                    break
            self.next_history = time.monotonic() + 50

    def run(self):
        while not self.bridge.stop.is_set():
            try:
                self.tick()
                self.healthy_at = time.monotonic()
                self.bridge.stop.wait(10)
            except Exception as exc:
                # Only disclose coarse local error codes. Provider URLs can carry credentials.
                kind = type(exc).__name__
                try:
                    audit(self.work, "feed_error", error=kind)
                    self.bridge.state["last_error"] = kind
                    write(self.work / "state.json", self.bridge.state)
                except Exception:
                    # Reporting must never end the loop: on 2026-12-05 the second state write
                    # raised inside this handler and the feed thread stopped for two days.
                    pass
                self.bridge.stop.wait(60 if isinstance(exc, BudgetExceeded) else 10)


# A healthy loop finishes a tick every ~10 s; one slow weather or history call stays well under this.
FEED_STALL_SECONDS = 600
WATCHDOG_INTERVAL_SECONDS = 30
WATCHDOG_EXIT_CODE = 3


def watchdog_reason(feed, worker, clock=None):
    if not worker.is_alive():
        return "feed_thread_stopped"
    if (clock or time.monotonic)() - feed.healthy_at > FEED_STALL_SECONDS:
        return "feed_stalled"
    return None


RESTART_REQUEST_FILE = "RESTART_REQUESTED"
RESTART_EXIT_CODE = 4


def restart_allowed(feed, at=None):
    """Honour a restart request only when it cannot cost an hour of predictions.

    The next hour needs an inventory receipt from the five minutes before it, so a restart is
    safe at :40-:52, or at any time while nothing is being served.
    """
    if not (feed.work / RESTART_REQUEST_FILE).exists():
        return False
    minute = (at or now()).minute
    return feed.bridge.state.get("status") != "ready" or 40 <= minute <= 52


def watch_feed(feed, worker, exit=os._exit):
    """End the process when the feed is dead so the supervisor (serve.ps1) starts a fresh one.

    A process that answers HTTP but no longer collects looks healthy to the backend
    (ai_available=true) while every prediction goes stale. The same exit also serves a
    restart request file, so code can be reloaded without administrator rights.
    """
    while not feed.bridge.stop.wait(WATCHDOG_INTERVAL_SECONDS):
        reason = watchdog_reason(feed, worker)
        code = WATCHDOG_EXIT_CODE
        if reason is None and restart_allowed(feed):
            reason, code = "restart_requested", RESTART_EXIT_CODE
            try:
                (feed.work / RESTART_REQUEST_FILE).unlink()
            except OSError:
                pass
        if reason is None:
            continue
        try:
            audit(feed.work, "watchdog_exit", reason=reason,
                  seconds_since_healthy_tick=round(time.monotonic() - feed.healthy_at, 1))
        except Exception:
            pass
        exit(code)
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--port", type=int, default=18101)
    args = parser.parse_args()
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    project = Path(__file__).resolve().parents[2]
    with (work / "http_service.lock").open("a+b") as lock, socket.socket() as listen:
        if lock.seek(0, 2) == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        listen.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listen.bind(("127.0.0.1", args.port))
        app = create_app(private_values()["CYCLEON_SERVICE_TOKEN"], weather_directory=work)
        bridge = LiveBridge(app, project, work, args.port)
        feed = HourlyFeed(bridge)
        @asynccontextmanager
        async def lifespan(app):
            worker = threading.Thread(target=feed.run, name="CycleOn-hourly-inputs", daemon=True)
            worker.start()
            threading.Thread(target=watch_feed, args=(feed, worker), name="CycleOn-feed-watchdog", daemon=True).start()
            try:
                yield
            finally:
                bridge.stop.set()
                worker.join(timeout=25)
        app.router.lifespan_context = lifespan
        @app.get("/internal/ai-data/v1/live-status")
        def live_status():
            return bridge.state_copy()
        uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning")).run(sockets=[listen])


if __name__ == "__main__":
    main()
