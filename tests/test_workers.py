"""The event worker loop and the Telegram routing for worker agents."""

from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.types import Update
from sqlalchemy import select

from app.agents.common import WorkerCtx
from app.bot import worker_handlers
from app.db.models import Event, Patient, Waitlist
from app.services import booking
from app.workers.agents import build_worker
from app.workers.runner import EventWorker
from tests.conftest import NOW
from tests.fakes import FakeMessenger


async def test_worker_runs_each_event_once(session_factory):
    seen: list[int] = []

    async def handler(ctx, event):
        seen.append(event.id)

    worker = EventWorker(WorkerCtx(session_factory=session_factory, messenger=FakeMessenger()))
    worker.on(("appointment_cancelled",), handler)
    async with session_factory() as s:
        s.add_all([Event(type="appointment_cancelled", agent="t", payload={}),
                   Event(type="appointment_booked", agent="t", payload={})])
        await s.commit()
    assert await worker.poll_once() == 1
    assert await worker.poll_once() == 0
    assert len(seen) == 1


async def test_worker_keeps_going_when_a_handler_fails(session_factory):
    async def boom(ctx, event):
        raise RuntimeError("x")

    worker = EventWorker(WorkerCtx(session_factory=session_factory, messenger=FakeMessenger()))
    worker.on(("invoice_paid",), boom)
    async with session_factory() as s:
        s.add(Event(type="invoice_paid", agent="t", payload={}))
        await s.commit()
    assert await worker.poll_once() == 1


async def test_built_worker_turns_a_cancellation_into_offers(session_factory, monkeypatch):
    async with session_factory() as s:
        s.add(Patient(id=10, name="منتظر", telegram_chat_id=1000))
        await s.flush()
        await booking.join_waitlist(s, patient_id=10, service_id=1)
        appt = await booking.book_appointment(s, patient_id=1, service_id=1, doctor_id=1,
                                              starts_at=datetime(2026, 12, 22, 16), now=NOW)
        await booking.cancel_appointment(s, patient_id=1, appointment_id=appt.id, now=NOW)
        await s.commit()
    messenger = FakeMessenger()
    worker = build_worker(session_factory, messenger)
    worker.ctx.now = lambda: NOW
    from tests.fakes import failing_model
    worker.ctx.model = failing_model()
    await worker.poll_once()
    await worker.sweep_once(force=True)
    assert [m["chat_id"] for m in messenger.sent] == [1000]


def _text_update(chat_id: int, text: str) -> Update:
    return Update.model_validate({
        "update_id": 1,
        "message": {"message_id": 1, "date": 0, "text": text,
                    "chat": {"id": chat_id, "type": "private"},
                    "from": {"id": chat_id, "is_bot": False, "first_name": "x"}},
    })


async def test_plain_text_falls_through_to_reception(session_factory, monkeypatch):
    monkeypatch.setattr(worker_handlers, "SessionLocal", session_factory)
    reached: list[str] = []
    reception = Router()

    @reception.message(F.text)
    async def fake_reception(message):
        reached.append(message.text)

    dp = Dispatcher()
    monkeypatch.setattr(worker_handlers.router, "_parent_router", None)  # other tests attach it too
    dp.include_router(worker_handlers.router)
    dp.include_router(reception)
    bot = Bot("42:TEST")
    await dp.feed_update(bot, _text_update(111, "أبي موعد"))
    assert reached == ["أبي موعد"]

    # With an open offer, an unclear message still reaches reception.
    async with session_factory() as s:
        s.add(Waitlist(patient_id=1, service_id=1, position=1, status="offered"))
        await s.commit()
    monkeypatch.setattr(worker_handlers.waitlist_llm, "read_answer", _unclear)
    await dp.feed_update(bot, _text_update(111, "كم السعر؟"))
    assert reached == ["أبي موعد", "كم السعر؟"]
    await bot.session.close()


async def _unclear(ctx, text):
    return "unclear"
