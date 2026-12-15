"""Delivers call-backs when they fall due: one background thread, inside the Hermes gateway only.

The thread checks each agent's pending file about once a second. A call-back that's due is sent
through the gateway's live adapter for its platform, the same way Hermes' cron delivery sends to a
connected chat, on the gateway's own event loop and inside the agent's profile scope (one gateway can
run several agents). Outside the gateway (``hermes chat``) nothing is delivered: the call-back stays
in the file and the gateway sends it.

Hermes has no public plugin API for "send this text to that chat now", so this uses the same
internals cron does (``gateway.outbound.senders._live_adapter`` and the runner's event loop). If a
Hermes update moves them, delivery fails with a clear log line instead of silently.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import store

logger = logging.getLogger(__name__)

RETRY_S = 15.0  # the chat wasn't reachable (a speaker reconnecting, a phone line down): try again
TICK_S = 1.0


class NotReady(Exception):
    """The platform or chat isn't connected right now; worth another try."""


def _gateway_runner():
    """The running gateway, or None outside it (a ``hermes chat`` process)."""
    run = sys.modules.get("gateway.run")
    ref = getattr(run, "_gateway_runner_ref", None)
    try:
        return ref() if callable(ref) else None
    except Exception:
        return None


def deliver(home: Path, entry: dict) -> None:
    """Send *entry*'s message to its chat through the live gateway. Raises NotReady to retry."""
    import contextlib

    from gateway.config import Platform

    scope = contextlib.nullcontext()
    with contextlib.suppress(Exception):
        from agent.runtime_scope import bind_profile_scope
        scope = bind_profile_scope(home)
    with scope:
        from gateway.outbound.senders import _live_adapter
        try:
            platform = Platform(entry["platform"])
        except ValueError as exc:
            raise NotReady(f"platform {entry['platform']!r} isn't loaded") from exc
        runner, adapter = _live_adapter(platform, entry["chat_id"])
        loop = getattr(runner, "_gateway_loop", None)
        if adapter is None or loop is None or not loop.is_running():
            raise NotReady(f"{entry['platform']} isn't connected")
        future = asyncio.run_coroutine_threadsafe(adapter.send(entry["chat_id"], entry["message"]), loop)
        result = future.result(timeout=30)
        if not getattr(result, "success", False):
            raise NotReady(getattr(result, "error", None) or "the send failed")


class Scheduler:
    def __init__(self, deliver_fn: Callable[[Path, dict], None] = deliver,
                 in_gateway: Callable[[], bool] = lambda: _gateway_runner() is not None) -> None:
        self.deliver_fn = deliver_fn
        self.in_gateway = in_gateway
        self.homes: set[Path] = set()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    def watch(self, home: Path) -> None:
        """Deliver this agent's call-backs; starts the thread the first time."""
        with self._lock:
            self.homes.add(Path(home))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="call-back", daemon=True)
                self._thread.start()
        self._wake.set()

    def _run(self) -> None:
        while True:
            try:
                if self.in_gateway():
                    self.tick()
            except Exception:
                logger.warning("call-back: delivery check failed", exc_info=True)
            self._wake.wait(TICK_S)
            self._wake.clear()

    def tick(self, now: Optional[float] = None) -> None:
        with self._lock:
            homes = list(self.homes)
        for home in homes:
            for entry in store.take_due(home, now):
                self._send(home, entry, time.time() if now is None else now)

    def _send(self, home: Path, entry: dict, now: float) -> None:
        late = now - entry["due"]
        where = f"{entry['platform']}:{entry['chat_id']}"
        if late > store.STALE_S and not entry.get("retry_at"):
            logger.warning("call-back: dropped %s for %s, %d min late (the gateway wasn't running)",
                           entry["id"], where, late // 60)
            return
        try:
            self.deliver_fn(home, entry)
        except NotReady as exc:
            if late > store.STALE_S:
                logger.warning("call-back: gave up on %s for %s: %s", entry["id"], where, exc)
                return
            logger.info("call-back: %s for %s not delivered yet (%s); trying again in %d s",
                        entry["id"], where, exc, RETRY_S)
            store.put_back(home, {**entry, "retry_at": now + RETRY_S})
            return
        except Exception:
            logger.warning("call-back: %s for %s failed", entry["id"], where, exc_info=True)
            return
        logger.info("call-back: delivered %s to %s (%.1f s after it was due)", entry["id"], where, max(late, 0))


SCHEDULER = Scheduler()
