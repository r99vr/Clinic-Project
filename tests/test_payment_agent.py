"""Payment agent: visit ended -> invoice -> fake payment -> review request, plus the unpaid reminder."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import Update
from fastapi import FastAPI
from sqlalchemy import select

from app.agents.common import WorkerCtx
from app.agents.payment import llm
from app.agents.payment import service as pay
from app.bot import worker_handlers
from app.dashboard import queries, simulate
from app.dashboard import router as dashboard_router
from app.db.models import Appointment, Event, Invoice, Patient
from app.services import visits
from app.services.booking import BookingError, now_utc
from app.workers.agents import build_worker
from tests.conftest import NOW
from tests.fakes import FakeMessenger, failing_model, model_returning

TODAY_4PM = datetime(2026, 12, 21, 13, 0, tzinfo=timezone.utc)


def _ctx(session_factory, model=None, now=now_utc):
    return WorkerCtx(session_factory=session_factory, messenger=FakeMessenger(),
                     model=model or failing_model(), now=now)


async def _add_visit(session_factory, *, patient_id=1, starts_at=TODAY_4PM, status="confirmed") -> int:
    async with session_factory() as s:
        appt = Appointment(patient_id=patient_id, doctor_id=1, service_id=1, starts_at=starts_at,
                           ends_at=starts_at + timedelta(minutes=30), status=status)
        s.add(appt)
        await s.commit()
        return appt.id


async def _ended_visit(session_factory, **kwargs) -> int:
    appt_id = await _add_visit(session_factory, **kwargs)
    async with session_factory() as s:
        await visits.complete_visit(s, appt_id, now=NOW)
        await s.commit()
    return appt_id


async def _invoice(session_factory, appt_id) -> Invoice | None:
    async with session_factory() as s:
        return await s.scalar(select(Invoice).where(Invoice.appointment_id == appt_id))


async def _types(session_factory) -> list[str]:
    async with session_factory() as s:
        return list((await s.scalars(select(Event.type).order_by(Event.id))).all())


async def test_complete_visit_updates_patient_and_refuses_repeats(session_factory):
    appt_id = await _ended_visit(session_factory)
    async with session_factory() as s:
        assert (await s.get(Appointment, appt_id)).status == "completed"
        patient = await s.get(Patient, 1)
        assert patient.last_visit_at.isoformat() == "2026-12-21"
        assert patient.next_recall_date == patient.last_visit_at + timedelta(days=180)
        with pytest.raises(BookingError, match="appointment_not_active"):
            await visits.complete_visit(s, appt_id, now=NOW)
    tomorrow = await _add_visit(session_factory, starts_at=TODAY_4PM + timedelta(days=1))
    async with session_factory() as s:
        with pytest.raises(BookingError, match="appointment_in_future"):
            await visits.complete_visit(s, tomorrow, now=NOW)


async def test_visit_to_payment_to_review_request(session_factory):
    """The whole demo path through the real worker wiring."""
    appt_id = await _ended_visit(session_factory)
    messenger = FakeMessenger()
    worker = build_worker(session_factory, messenger)
    worker.ctx.model = failing_model()

    await worker.poll_once()
    await worker.sweep_once(force=True)
    invoice = await _invoice(session_factory, appt_id)
    [msg] = messenger.sent
    assert msg["chat_id"] == 111 and "٢٠٠ ريال" in msg["text"] and pay.FAKE_NOTE in msg["text"]
    assert msg["buttons"][0][0].data == f"py:{invoice.id}"
    assert invoice.status == "pending" and invoice.amount_sar == 200

    reply = await pay.pay(worker.ctx, invoice_id=invoice.id, chat_id=111)
    assert "تم الدفع" in reply
    await worker.poll_once()
    assert len(messenger.sent) == 2 and "تجربتك" in messenger.sent[1]["text"]
    assert await _types(session_factory) == [
        "visit_completed", "invoice_created", "invoice_sent", "invoice_paid", "review_requested"]


async def test_invoice_is_created_and_sent_once(session_factory):
    appt_id = await _ended_visit(session_factory)
    ctx = _ctx(session_factory)
    await asyncio.gather(*(pay.invoice_visit(ctx, appt_id) for _ in range(3)))
    assert len(ctx.messenger.sent) == 1
    assert (await _types(session_factory)).count("invoice_created") == 1


async def test_double_tap_pays_once_and_other_chats_cannot_pay(session_factory):
    appt_id = await _ended_visit(session_factory)
    ctx = _ctx(session_factory)
    await pay.invoice_visit(ctx, appt_id)
    invoice = await _invoice(session_factory, appt_id)

    assert "ما لقينا" in await pay.pay(ctx, invoice_id=invoice.id, chat_id=222)
    assert (await _invoice(session_factory, appt_id)).status == "pending"

    replies = await asyncio.gather(*(pay.pay(ctx, invoice_id=invoice.id, chat_id=111) for _ in range(2)))
    assert sum("تم الدفع" in r for r in replies) == 1 and sum("مدفوعة من قبل" in r for r in replies) == 1
    assert (await _types(session_factory)).count("invoice_paid") == 1
    paid = await _invoice(session_factory, appt_id)
    assert paid.status == "paid" and paid.paid_at and paid.moyasar_payment_id.startswith("fake_")


async def test_patient_without_telegram_still_gets_an_invoice(session_factory):
    async with session_factory() as s:
        s.add(Patient(id=10, name="بدون"))
        await s.commit()
    appt_id = await _ended_visit(session_factory, patient_id=10)
    ctx = _ctx(session_factory)
    assert await pay.invoice_visit(ctx, appt_id) is False
    assert (await _invoice(session_factory, appt_id)).status == "pending"
    async with session_factory() as s:
        ev = await s.scalar(select(Event).where(Event.type == "invoice_send_failed"))
    assert ev.payload["reason"] == "no_telegram"


async def test_sweep_invoices_visits_the_loop_missed(session_factory):
    appt_id = await _ended_visit(session_factory)
    ctx = _ctx(session_factory)
    assert await pay.invoice_missed_visits(ctx) == 1
    assert (await _invoice(session_factory, appt_id)) is not None
    assert await pay.invoice_missed_visits(ctx) == 0


async def test_unpaid_invoice_gets_one_reminder_and_counts_as_recovered(session_factory):
    appt_id = await _ended_visit(session_factory)
    ctx = _ctx(session_factory, model=model_returning("فاتورتك الأخيرة لسا تنتظرك، وقت ما يناسبك 🌷"))
    await pay.invoice_visit(ctx, appt_id)
    assert (await pay.remind_unpaid(ctx)).sent == 0  # too early

    ctx.now = lambda: now_utc() + timedelta(hours=25)
    assert (await pay.remind_unpaid(ctx)).sent == 1
    assert (await pay.remind_unpaid(ctx)).sent == 0
    reminder = ctx.messenger.sent[-1]
    assert "وقت ما يناسبك" in reminder["text"] and "٢٠٠ ريال" in reminder["text"]

    invoice = await _invoice(session_factory, appt_id)
    await pay.pay(ctx, invoice_id=invoice.id, chat_id=111)
    async with session_factory() as s:
        data = await queries.recovered(s, ctx.now() + timedelta(minutes=1))
    assert {i["key"]: i["amount_sar"] for i in data["items"]}["payment_reminder"] == 200.0


async def test_paid_and_unreachable_invoices_are_not_chased(session_factory):
    paid_appt = await _ended_visit(session_factory)
    blocked_appt = await _ended_visit(session_factory, patient_id=2, starts_at=TODAY_4PM + timedelta(hours=1))
    ctx = _ctx(session_factory)
    await pay.invoice_visit(ctx, paid_appt)
    await pay.invoice_visit(ctx, blocked_appt)
    await pay.pay(ctx, invoice_id=(await _invoice(session_factory, paid_appt)).id, chat_id=111)

    ctx.now = lambda: now_utc() + timedelta(hours=25)
    ctx.messenger.fail_for = {222}
    first = await pay.remind_unpaid(ctx)
    assert (first.sent, first.failed) == (0, 1)
    second = await pay.remind_unpaid(ctx)
    assert (second.sent, second.failed) == (0, 0)
    assert (await _invoice(session_factory, blocked_appt)).reminder_sent_at is None


@pytest.mark.parametrize("bad", ["عليك ٢٠٠ ريال", "ادفع هنا http://x.y", "سطر\nسطر", "", "ط" * 200])
async def test_reminder_line_rejects_amounts_links_and_long_text(session_factory, bad):
    ctx = _ctx(session_factory, model=model_returning(bad))
    assert await llm.reminder_line(ctx, "تنظيف") == llm.FALLBACK


async def test_pay_button_goes_through_the_bot(session_factory, monkeypatch):
    monkeypatch.setattr(worker_handlers, "SessionLocal", session_factory)
    shown: list[str] = []

    async def fake_finish(cb, text):
        shown.append(text)

    monkeypatch.setattr(worker_handlers, "_finish", fake_finish)
    monkeypatch.setattr(worker_handlers.router, "_parent_router", None)  # other tests attach it too
    appt_id = await _ended_visit(session_factory)
    await pay.invoice_visit(_ctx(session_factory), appt_id)
    invoice = await _invoice(session_factory, appt_id)

    dp = Dispatcher()
    dp.include_router(worker_handlers.router)
    bot = Bot("42:TEST")
    await dp.feed_update(bot, Update.model_validate({
        "update_id": 1,
        "callback_query": {
            "id": "1", "chat_instance": "c", "data": pay.pay_data(invoice.id),
            "from": {"id": 111, "is_bot": False, "first_name": "x"},
            "message": {"message_id": 5, "date": 1, "chat": {"id": 111, "type": "private"}, "text": "فاتورة"},
        },
    }))
    await bot.session.close()
    assert len(shown) == 1 and "تم الدفع" in shown[0]
    assert (await _invoice(session_factory, appt_id)).status == "paid"


async def test_dashboard_end_visit_endpoint(session_factory, monkeypatch):
    monkeypatch.setattr(dashboard_router, "SessionLocal", session_factory)
    monkeypatch.setattr(dashboard_router.settings, "dashboard_token", "secret")
    appt_id = await _add_visit(session_factory, starts_at=now_utc() - timedelta(minutes=30))
    app = FastAPI()
    app.include_router(dashboard_router.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        url = f"/api/dashboard/appointments/{appt_id}/complete"
        headers = {"X-Dashboard-Token": "secret"}
        assert (await client.post(url)).status_code == 401
        assert (await client.post(url, headers=headers)).json() == {"id": appt_id, "status": "completed"}
        assert (await client.post(url, headers=headers)).status_code == 409
        assert (await client.post("/api/dashboard/appointments/9999/complete", headers=headers)).status_code == 404


async def test_staff_record_a_payment_at_the_clinic(session_factory, monkeypatch):
    monkeypatch.setattr(dashboard_router, "SessionLocal", session_factory)
    monkeypatch.setattr(dashboard_router.settings, "dashboard_token", "")
    async with session_factory() as s:
        s.add(Patient(id=10, name="بدون تيليقرام"))
        await s.commit()
    no_telegram = await _ended_visit(session_factory, patient_id=10)
    on_telegram = await _ended_visit(session_factory, starts_at=TODAY_4PM + timedelta(hours=1))
    ctx = _ctx(session_factory)
    app = FastAPI()
    app.include_router(dashboard_router.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        url = "/api/dashboard/appointments/{}/pay"
        assert (await client.post(url.format(no_telegram))).status_code == 404  # no invoice yet
        for appt_id in (no_telegram, on_telegram):
            await pay.invoice_visit(ctx, appt_id)
            assert (await client.post(url.format(appt_id))).json() == {"id": appt_id, "invoice_status": "paid"}
            assert (await client.post(url.format(appt_id))).status_code == 409
    async with session_factory() as s:
        paid = (await s.scalars(select(Event).where(Event.type == "invoice_paid").order_by(Event.id))).all()
    assert [(e.appointment_id, e.payload["method"]) for e in paid] == [(no_telegram, "clinic"), (on_telegram, "clinic")]
    # The pay button already sitting in the patient's chat can't charge them again.
    invoice = await _invoice(session_factory, on_telegram)
    assert "مدفوعة من قبل" in await pay.pay(ctx, invoice_id=invoice.id, chat_id=111)


async def test_simulate_day_knows_the_payment_job(monkeypatch):
    monkeypatch.setattr(simulate, "_JOBS", {})
    assert "payment" in [j.name for j in simulate.registered_jobs()]
