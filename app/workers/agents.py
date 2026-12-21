"""Wire the worker agents onto one EventWorker."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.common import WorkerCtx
from app.agents.payment import service as payment
from app.agents.plan_followup import service as plan_followup
from app.agents.reviews import service as reviews
from app.agents.waitlist import service as waitlist
from app.bot.sender import Messenger
from app.workers.runner import EventWorker


def build_worker(session_factory: async_sessionmaker[AsyncSession], messenger: Messenger) -> EventWorker:
    worker = EventWorker(WorkerCtx(session_factory=session_factory, messenger=messenger))
    worker.on(waitlist.TRIGGER_EVENTS, waitlist.handle_freed_slot)
    worker.every(30, waitlist.expire_offers)
    worker.on(payment.TRIGGER_EVENTS, payment.handle_visit_completed)
    worker.every(60, payment.invoice_missed_visits)
    worker.every(300, payment.remind_unpaid)
    worker.on(reviews.TRIGGER_EVENTS, reviews.handle_paid)
    worker.every(60, reviews.alert_silent_low_ratings)
    worker.on(plan_followup.TRIGGER_EVENTS, plan_followup.handle_visit_completed)
    return worker
