"""One background loop for the event-driven agents.

Every few seconds it reads new rows of the `events` table for the types the
agents subscribe to, and runs each agent's periodic sweeps when they are due.

Handlers must be idempotent: on start the loop looks back a little way so an
event written just before a restart isn't lost, and it re-reads a short recent
window each poll because rows from concurrent transactions can commit out of
id order.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select

from app.agents.common import WorkerCtx
from app.db.models import Event
from app.services.booking import now_utc

log = logging.getLogger(__name__)

EventHandler = Callable[[WorkerCtx, Event], Awaitable[None]]
Sweep = Callable[[WorkerCtx], Awaitable[object]]


@dataclass
class EventWorker:
    ctx: WorkerCtx
    poll_seconds: float = 2.0
    # Events newer than this are (re)read each poll; already-seen ids are skipped.
    window: timedelta = timedelta(minutes=10)
    handlers: dict[str, list[EventHandler]] = field(default_factory=dict)
    sweeps: list[tuple[float, Sweep]] = field(default_factory=list)
    _seen: set[int] = field(default_factory=set)
    _seen_order: deque[int] = field(default_factory=deque)
    _last_sweep: dict[int, float] = field(default_factory=dict)
    _task: asyncio.Task | None = None

    def on(self, event_types: tuple[str, ...] | list[str], handler: EventHandler) -> None:
        for t in event_types:
            self.handlers.setdefault(t, []).append(handler)

    def every(self, seconds: float, sweep: Sweep) -> None:
        self.sweeps.append((seconds, sweep))

    async def poll_once(self) -> int:
        """Handle new events once. Returns how many were handled."""
        if not self.handlers:
            return 0
        since = now_utc() - self.window
        async with self.ctx.session_factory() as s:
            events = list(
                (
                    await s.scalars(
                        select(Event)
                        .where(Event.type.in_(list(self.handlers)), Event.created_at > since)
                        .order_by(Event.id)
                        .limit(200)
                    )
                ).all()
            )
        handled = 0
        for event in events:
            if event.id in self._seen:
                continue
            self._remember(event.id)
            for handler in self.handlers.get(event.type, []):
                try:
                    await handler(self.ctx, event)
                except Exception:
                    log.exception("Handler %s failed on event %s", getattr(handler, "__qualname__", handler), event.id)
            handled += 1
        return handled

    async def sweep_once(self, *, force: bool = False) -> None:
        loop_now = asyncio.get_running_loop().time()
        for i, (interval, sweep) in enumerate(self.sweeps):
            if not force and loop_now - self._last_sweep.get(i, float("-inf")) < interval:
                continue
            self._last_sweep[i] = loop_now
            try:
                await sweep(self.ctx)
            except Exception:
                log.exception("Sweep %s failed", getattr(sweep, "__qualname__", sweep))

    def _remember(self, event_id: int) -> None:
        self._seen.add(event_id)
        self._seen_order.append(event_id)
        while len(self._seen_order) > 5000:
            self._seen.discard(self._seen_order.popleft())

    async def run(self) -> None:
        log.info("Event worker started: %s", sorted(self.handlers))
        while True:
            try:
                await self.poll_once()
                await self.sweep_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # DB down for a moment etc.: keep going
                log.exception("Event worker poll failed")
            await asyncio.sleep(self.poll_seconds)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run(), name="event-worker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
