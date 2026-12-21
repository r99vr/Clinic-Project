"""The dashboard's "simulate day" button: run every scheduled agent once, right now.

Scheduled agents register here (besides their APScheduler job) so the button picks
them up without the dashboard knowing about each one:

    from app.dashboard.simulate import register_simulated_job

    async def run_recall_once(ctx: SimulateCtx) -> dict: ...
    register_simulated_job("recall", "الاستدعاء", run_recall_once)

A job gets a SimulateCtx and returns a small JSON-able dict (counts) that goes into
the `day_simulated` event. A failing job is logged and reported, the others still run.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Event

log = logging.getLogger(__name__)

AGENT = "dashboard"


@dataclass
class SimulateCtx:
    session_factory: async_sessionmaker[AsyncSession]
    bot: Bot | None


JobFn = Callable[[SimulateCtx], Awaitable[Any]]


@dataclass(frozen=True)
class SimulatedJob:
    name: str
    label: str
    run: JobFn
    needs_bot: bool = True


_JOBS: dict[str, SimulatedJob] = {}
_lock = asyncio.Lock()


def register_simulated_job(name: str, label: str, run: JobFn, *, needs_bot: bool = True) -> None:
    _JOBS[name] = SimulatedJob(name, label, run, needs_bot)


def registered_jobs() -> list[SimulatedJob]:
    _register_builtin()
    return list(_JOBS.values())


def _to_jsonable(result: Any) -> Any:
    if dataclasses.is_dataclass(result) and not isinstance(result, type):
        return dataclasses.asdict(result)
    if isinstance(result, (dict, list, str, int, float, bool)) or result is None:
        return result
    return str(result)


async def _run_reminders(ctx: SimulateCtx) -> Any:
    from app.agents.reminder.agent import run_reminders

    assert ctx.bot is not None
    return await run_reminders(bot=ctx.bot, session_factory=ctx.session_factory)


def _worker_ctx(ctx: SimulateCtx) -> Any:
    from app.agents.common import WorkerCtx
    from app.bot.sender import TelegramMessenger

    assert ctx.bot is not None
    return WorkerCtx(session_factory=ctx.session_factory, messenger=TelegramMessenger(ctx.bot))


async def _run_recall(ctx: SimulateCtx) -> Any:
    from app.agents.recall.service import run_recall

    return await run_recall(_worker_ctx(ctx))


async def _run_plan_followups(ctx: SimulateCtx) -> Any:
    from app.agents.plan_followup.service import run_plan_followups

    return await run_plan_followups(_worker_ctx(ctx))


async def _run_payment_reminders(ctx: SimulateCtx) -> Any:
    from app.agents.common import WorkerCtx
    from app.agents.payment.service import remind_unpaid
    from app.bot.sender import TelegramMessenger

    assert ctx.bot is not None
    worker_ctx = WorkerCtx(session_factory=ctx.session_factory, messenger=TelegramMessenger(ctx.bot))
    # A simulated day has passed, so invoices sent today are due for their reminder.
    return await remind_unpaid(worker_ctx, remind_after=timedelta(0))


def _register_builtin() -> None:
    if "reminders" not in _JOBS:
        register_simulated_job("reminders", "التذكير بالمواعيد", _run_reminders)
    if "recall" not in _JOBS:
        register_simulated_job("recall", "الاستدعاء", _run_recall)
    if "plan_followup" not in _JOBS:
        register_simulated_job("plan_followup", "متابعة خطط العلاج", _run_plan_followups)
    if "payment" not in _JOBS:
        register_simulated_job("payment", "تذكير الفواتير", _run_payment_reminders)


def is_running() -> bool:
    return _lock.locked()


async def simulate_day(ctx: SimulateCtx) -> dict:
    """Run every registered job once, in order. One run at a time."""
    if _lock.locked():
        return {"status": "busy", "jobs": []}
    async with _lock:
        jobs = registered_jobs()
        async with ctx.session_factory() as s:
            s.add(Event(type="day_simulation_started", agent=AGENT,
                        payload={"jobs": [j.label for j in jobs]}))
            await s.commit()
        started = time.monotonic()
        report = []
        for job in jobs:
            entry: dict[str, Any] = {"name": job.name, "label": job.label}
            if job.needs_bot and ctx.bot is None:
                entry.update(status="skipped", reason="no_bot")
            else:
                try:
                    entry.update(status="ok", result=_to_jsonable(await job.run(ctx)))
                except Exception as exc:  # one broken agent must not stop the demo
                    log.exception("Simulated job %s failed", job.name)
                    entry.update(status="error", error=type(exc).__name__)
            report.append(entry)
        seconds = round(time.monotonic() - started, 1)
        async with ctx.session_factory() as s:
            s.add(Event(type="day_simulated", agent=AGENT, payload={"jobs": report, "seconds": seconds}))
            await s.commit()
        return {"status": "done", "jobs": report, "seconds": seconds}
