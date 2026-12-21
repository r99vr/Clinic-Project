"""One shared APScheduler for every scheduled agent (reminders, recall, follow-ups...).

Agents register their jobs in `register_jobs()`; `start_scheduler()` is called from
the FastAPI lifespan (app/main.py) and from local polling (app/bot/polling.py).

Run only ONE api process (one uvicorn worker): the scheduler lives in memory.
The reminder job also locks rows, so a second process would not double-send,
but other agents may not be that careful.
"""

from __future__ import annotations

import logging
from datetime import timezone

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import settings

log = logging.getLogger(__name__)

scheduler = AsyncIOScheduler(timezone=timezone.utc)


def register_jobs(bot: Bot) -> None:
    from app.agents.reminder.agent import run_reminders
    from app.db.session import SessionLocal

    if settings.reminders_enabled:
        scheduler.add_job(
            run_reminders,
            "interval",
            seconds=settings.reminder_interval_seconds,
            kwargs={"bot": bot, "session_factory": SessionLocal},
            id="reminders",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )


def start_scheduler(bot: Bot | None) -> None:
    if bot is None:
        log.warning("No Telegram bot; scheduled agents are off")
        return
    register_jobs(bot)
    if not scheduler.running:
        scheduler.start()
        log.info("Scheduler started with jobs: %s", [j.id for j in scheduler.get_jobs()])


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
