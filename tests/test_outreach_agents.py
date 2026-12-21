"""Recall and treatment-plan follow-up: who is messaged and how often, the buttons,
chat bookings credited to the agent, and steps ticked off after visits."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from aiogram.methods import EditMessageText
from aiogram.types import CallbackQuery, Chat, Message, User
from pydantic_ai import ModelMessagesTypeAdapter
from sqlalchemy import select

from app.agents import outreach
from app.agents.common import WorkerCtx
from app.agents.plan_followup.service import handle_visit_completed, next_step, run_plan_followups
from app.agents.recall.service import recall_service, run_recall, since_last_visit
from app.agents.reception.chat import load_history
from app.bot import worker_handlers
from app.dashboard import simulate
from app.db.models import Appointment, Event, Patient, TreatmentPlan
from app.services import booking
from tests.conftest import NOW
from tests.fakes import FakeMessenger, failing_model, model_returning
from tests.test_reminder import make_bot

TODAY = date(2026, 12, 21)


@pytest.fixture
def ctx(session_factory):
    return WorkerCtx(session_factory=session_factory, messenger=FakeMessenger(),
                     model=model_returning("هلا أحمد، اشتقنا لك"), now=lambda: NOW)


def later(ctx, **delta) -> WorkerCtx:
    return replace(ctx, now=lambda: NOW + timedelta(**delta))


async def make_due(factory, patient_id=1, *, days=180, overdue=0, telegram=True):
    async with factory() as s:
        p = await s.get(Patient, patient_id)
        p.next_recall_date = TODAY - timedelta(days=overdue)
        p.last_visit_at = p.next_recall_date - timedelta(days=days)
        if not telegram:
            p.telegram_chat_id = None
        await s.commit()


async def add_plan(factory, services=(2, 1), *, patient_id=1, age_days=20) -> int:
    async with factory() as s:
        plan = TreatmentPlan(
            patient_id=patient_id, doctor_id=1, title="حشوات",
            remaining_steps=[{"service_id": i, "service": f"خدمة {i}", "done": False} for i in services],
            created_at=NOW - timedelta(days=age_days),
        )
        s.add(plan)
        await s.commit()
        return plan.id


async def add_visit(factory, service_id, *, days_ago=5, status="completed", patient_id=1):
    start = NOW - timedelta(days=days_ago)
    async with factory() as s:
        s.add(Appointment(patient_id=patient_id, doctor_id=1, service_id=service_id, starts_at=start,
                          ends_at=start + timedelta(minutes=30), status=status))
        await s.commit()


async def all_of(factory, model):
    async with factory() as s:
        return list((await s.scalars(select(model).order_by(model.id))).all())


async def types(factory) -> list[str]:
    return [e.type for e in await all_of(factory, Event)]


def buttons(msg) -> list[str]:
    return [b.data for row in msg["buttons"] for b in row]


# ---------------------------------------------------------------- recall


async def test_recall_writes_only_to_due_patients_with_nothing_booked(ctx, session_factory):
    await make_due(session_factory, 1)
    async with session_factory() as s:
        (await s.get(Patient, 2)).next_recall_date = TODAY + timedelta(days=1)
        await s.commit()

    assert (await run_recall(ctx)).sent == 1

    (msg,) = ctx.messenger.sent
    assert msg["chat_id"] == 111
    assert msg["text"].startswith("هلا أحمد، اشتقنا لك") and "🦷 تنظيف" in msg["text"]
    *slots, other, not_now = buttons(msg)
    assert len(slots) == 3 and other == "rc:o:0:1" and not_now == "rc:n:0:1"
    assert all(len(d.encode()) <= 64 for d in buttons(msg))
    (event,) = await all_of(session_factory, Event)
    assert (event.type, event.agent, event.patient_id) == ("recall_sent", "recall", 1)


async def test_recall_skips_patient_who_is_coming_anyway(ctx, session_factory):
    await make_due(session_factory)
    await add_visit(session_factory, 2, days_ago=-3, status="booked")
    result = await run_recall(ctx)
    assert (result.sent, result.skipped) == (0, 1)
    assert ctx.messenger.sent == []


async def test_recall_limits_then_asks_staff_to_call(ctx, session_factory):
    await make_due(session_factory)
    for days, expected in [(0, 1), (0, 0), (13, 0), (14, 1), (15, 0)]:
        assert (await run_recall(later(ctx, days=days))).sent == expected, days
    assert (await run_recall(later(ctx, days=28))).needs_call == 1
    assert (await run_recall(later(ctx, days=60))).skipped == 1
    events = await all_of(session_factory, Event)
    assert [e.type for e in events] == ["recall_sent", "recall_sent", "recall_needs_call"]
    assert events[-1].payload["reason"] == "no_booking"


async def test_patient_without_telegram_goes_to_the_call_list_once(ctx, session_factory):
    await make_due(session_factory, telegram=False)
    assert (await run_recall(ctx)).needs_call == 1
    assert (await run_recall(ctx)).needs_call == 0
    (event,) = await all_of(session_factory, Event)
    assert event.payload["reason"] == "no_telegram"
    assert ctx.messenger.sent == []


async def test_failed_send_is_recorded_and_not_remembered(ctx, session_factory):
    await make_due(session_factory)
    ctx.messenger.fail_for.add(111)
    assert (await run_recall(ctx)).failed == 1
    assert await types(session_factory) == ["recall_failed"]
    async with session_factory() as s:
        assert await load_history(s, 111) == []


@pytest.mark.parametrize("model", [failing_model(), model_returning("هلا أحمد، تعال الساعة 5"), model_returning("هلا بأحمد"), model_returning("")])
async def test_bad_model_text_falls_back(ctx, session_factory, model):
    await make_due(session_factory)
    await run_recall(replace(ctx, model=model))
    assert ctx.messenger.sent[0]["text"].startswith("هلا أحمد 👋 مر على آخر زيارة لك ست شهور، وجا وقت تنظيف.")


async def test_recall_service_is_worked_out_from_the_dates(session_factory):
    await make_due(session_factory, days=30)
    async with session_factory() as s:
        assert (await recall_service(s, await s.get(Patient, 1))).id == 3
    await make_due(session_factory, days=99)  # matches nothing: go by the last visit
    await add_visit(session_factory, 3)
    async with session_factory() as s:
        assert (await recall_service(s, await s.get(Patient, 1))).id == 3


def test_since_last_visit():
    assert since_last_visit(None, TODAY) == "فترة"
    assert since_last_visit(TODAY - timedelta(days=30), TODAY) == "شهر"
    assert since_last_visit(TODAY - timedelta(days=200), TODAY) == "سبع شهور"
    assert since_last_visit(TODAY - timedelta(days=330), TODAY) == "أحد عشر شهر"
    assert since_last_visit(TODAY - timedelta(days=400), TODAY) == "سنة"


# ---------------------------------------------------------------- buttons


async def test_slot_button_books_once_with_the_agents_source(ctx, session_factory):
    await make_due(session_factory)
    await run_recall(ctx)
    data = buttons(ctx.messenger.sent[0])[0]

    assert "تم حجز موعدك" in (await outreach.press(ctx, data=data, chat_id=111)).text
    assert "محجوز من قبل" in (await outreach.press(ctx, data=data, chat_id=111)).text

    (appt,) = await all_of(session_factory, Appointment)
    assert (appt.source, appt.patient_id, appt.service_id, appt.status) == ("recall", 1, 1, "booked")
    booked = [e for e in await all_of(session_factory, Event) if e.type == "appointment_booked"]
    assert [(e.agent, e.payload["source"]) for e in booked] == [("recall", "recall")]


async def test_taken_slot_offers_fresh_times(ctx, session_factory):
    await make_due(session_factory, 1)
    await run_recall(ctx)
    data = buttons(ctx.messenger.sent[0])[0]
    doctor_id, ts = (int(x) for x in data.split(":")[4:])
    async with session_factory() as s:
        await booking.book_appointment(s, patient_id=2, service_id=1, doctor_id=doctor_id, now=NOW,
                                       starts_at=datetime.fromtimestamp(ts, timezone.utc))
        await s.commit()

    reply = await outreach.press(ctx, data=data, chat_id=111)
    assert "هالوقت راح" in reply.text
    fresh = [b.data for row in reply.buttons for b in row]
    assert data not in fresh and fresh[0].startswith("rc:b:")
    assert "تم حجز" in (await outreach.press(ctx, data=fresh[0], chat_id=111)).text


async def test_not_now_pauses_the_messages(ctx, session_factory):
    await make_due(session_factory)
    await run_recall(ctx)
    await outreach.press(ctx, data="rc:n:0:1", chat_id=111)
    assert (await run_recall(later(ctx, days=29))).sent == 0
    assert (await run_recall(later(ctx, days=30))).sent == 1


@pytest.mark.parametrize("data", ["rc:b:0:1", "rc:b:0:1:x:y", "zz:o:0:1", "rc:o", "rc:b:0:1:1:99999999999999999", "rc:x:0:1", "pf:o:999:1"])
async def test_broken_or_stale_button_data_is_harmless(ctx, session_factory, data):
    assert (await outreach.press(ctx, data=data, chat_id=111)) == outreach.GONE
    assert await all_of(session_factory, Appointment) == []


async def test_plan_button_of_another_patient_is_refused(ctx, session_factory):
    plan_id = await add_plan(session_factory, patient_id=1)
    assert await outreach.press(ctx, data=f"pf:n:{plan_id}:2", chat_id=222) == outreach.GONE


async def test_button_press_reaches_the_agent_through_the_router(session_factory, monkeypatch):
    monkeypatch.setattr(worker_handlers, "SessionLocal", session_factory)
    await make_due(session_factory)
    bot, api = make_bot()
    user = User(id=111, is_bot=False, first_name="أحمد")
    message = Message(message_id=5, date=NOW, chat=Chat(id=111, type="private"), text="...").as_(bot)
    query = CallbackQuery(id="1", from_user=user, chat_instance="x", message=message, data="rc:n:0:1")

    await worker_handlers.router.propagate_event("callback_query", query.as_(bot))

    (edit,) = api.of(EditMessageText)
    assert "نذكّرك بعدين" in edit.text
    assert await types(session_factory) == ["recall_snoozed"]


async def test_simulate_day_runs_both_agents(session_factory):
    await make_due(session_factory, telegram=False)
    await add_plan(session_factory, patient_id=1)
    bot, _ = make_bot()
    result = await simulate.simulate_day(simulate.SimulateCtx(session_factory=session_factory, bot=bot))
    jobs = {j["name"]: j for j in result["jobs"]}
    assert jobs["recall"]["result"]["needs_call"] == 1
    assert jobs["plan_followup"]["result"]["needs_call"] == 1


# ---------------------------------------------------------------- typed replies


async def test_reception_sees_the_message_and_its_booking_is_credited(ctx, session_factory):
    await make_due(session_factory)
    await run_recall(ctx)
    async with session_factory() as s:
        history = await load_history(s, 111)
        assert "🦷 تنظيف" in ModelMessagesTypeAdapter.dump_json(history).decode()

        assert await outreach.booking_source(s, patient_id=1, service_id=1, now=NOW) == "recall"
        assert await outreach.booking_source(s, patient_id=1, service_id=2, now=NOW) == "telegram"
        assert await outreach.booking_source(s, patient_id=2, service_id=1, now=NOW) == "telegram"
        assert await outreach.booking_source(s, patient_id=1, service_id=1, now=NOW + timedelta(days=8)) == "telegram"

        # One message earns one booking.
        s.add(Appointment(patient_id=1, doctor_id=1, service_id=1, starts_at=NOW + timedelta(days=1),
                          ends_at=NOW + timedelta(days=1, minutes=30), source="recall",
                          created_at=NOW + timedelta(minutes=5)))
        await s.flush()
        assert await outreach.booking_source(s, patient_id=1, service_id=1, now=NOW + timedelta(hours=1)) == "telegram"


# ---------------------------------------------------------------- treatment plans


async def test_plan_followup_offers_the_next_step_with_the_plans_doctor(ctx, session_factory):
    plan_id = await add_plan(session_factory, (2, 1))
    assert (await run_plan_followups(ctx)).sent == 1

    (msg,) = ctx.messenger.sent
    assert "🦷 حشوة" in msg["text"]
    slot = buttons(msg)[0]
    assert re.fullmatch(rf"pf:b:{plan_id}:2:1:\d+", slot)
    async with session_factory() as s:
        assert (await s.get(TreatmentPlan, plan_id)).last_followup_at == NOW

    assert "تم حجز" in (await outreach.press(ctx, data=slot, chat_id=111)).text
    (appt,) = await all_of(session_factory, Appointment)
    assert appt.source == "plan_followup"
    assert (await run_plan_followups(later(ctx, hours=1))).sent == 0  # the step is booked now


async def test_new_plan_gets_a_grace_period(ctx, session_factory):
    await add_plan(session_factory, age_days=1)
    assert (await run_plan_followups(ctx)).sent == 0
    assert (await run_plan_followups(later(ctx, days=1))).sent == 1


async def test_the_two_agents_do_not_write_on_the_same_day(ctx, session_factory):
    await make_due(session_factory)
    await add_plan(session_factory)
    assert (await run_recall(ctx)).sent == 1
    assert (await run_plan_followups(later(ctx, hours=1))).sent == 0
    assert (await run_plan_followups(later(ctx, days=3))).sent == 1


async def test_completed_visits_tick_steps_and_close_the_plan(ctx, session_factory):
    plan_id = await add_plan(session_factory, (2, 2))
    await add_visit(session_factory, 2, days_ago=30)  # before the plan: doesn't count
    await add_visit(session_factory, 2, days_ago=5)
    event = Event(type="visit_completed", agent="dashboard", patient_id=1)
    await handle_visit_completed(ctx, event)
    await handle_visit_completed(ctx, event)  # events can be re-read
    async with session_factory() as s:
        plan = await s.get(TreatmentPlan, plan_id)
        assert next_step(plan) == (1, 2) and plan.status == "active"

    await add_visit(session_factory, 2, days_ago=1)
    await run_plan_followups(ctx)  # the daily run catches up without the event
    async with session_factory() as s:
        assert (await s.get(TreatmentPlan, plan_id)).status == "completed"
    assert await types(session_factory) == ["plan_step_done", "plan_step_done", "plan_completed"]
    assert ctx.messenger.sent == []
