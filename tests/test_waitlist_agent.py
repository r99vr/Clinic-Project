"""Waitlist agent: offer a freed slot to 3 at once, first to accept wins."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.agents.common import WorkerCtx
from app.agents.waitlist import llm, service as wl
from app.db.models import Appointment, Event, Patient, Waitlist
from app.services import booking
from tests.conftest import NOW
from tests.fakes import FakeMessenger, failing_model, model_returning

# Tuesday 22 Dec 2026, 16:00 Riyadh.
SLOT = datetime(2026, 12, 22, 16, 0)


async def _setup(session_factory, *, waiting: int = 4, period=None, days=None, service_id: int = 1):
    """Patient 1 books then cancels SLOT; patients 10.. wait for `service_id`."""
    async with session_factory() as s:
        for i in range(waiting):
            s.add(Patient(id=10 + i, name=f"مريض{i}", telegram_chat_id=1000 + i))
        await s.flush()
        for i in range(waiting):
            await booking.join_waitlist(s, patient_id=10 + i, service_id=service_id,
                                        preferred_days=days, preferred_period=period)
        appt = await booking.book_appointment(s, patient_id=1, service_id=1, doctor_id=1, starts_at=SLOT, now=NOW)
        await booking.cancel_appointment(s, patient_id=1, appointment_id=appt.id, now=NOW)
        await s.commit()
        event = await s.scalar(select(Event).where(Event.type == "appointment_cancelled"))
    return appt.id, event


def _ctx(session_factory, now=NOW, model=None):
    return WorkerCtx(session_factory=session_factory, messenger=FakeMessenger(),
                     model=model or model_returning("هلا! فضى لك موعد 🎉"), now=lambda: now)


async def _statuses(session_factory) -> dict[int, str]:
    async with session_factory() as s:
        return dict((await s.execute(select(Waitlist.patient_id, Waitlist.status))).all())


async def test_offer_goes_to_first_three_with_buttons(session_factory):
    appt_id, event = await _setup(session_factory)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)

    assert sorted(m["chat_id"] for m in ctx.messenger.sent) == [1000, 1001, 1002]
    [msg] = ctx.messenger.to(1000)
    assert "هلا! فضى لك موعد" in msg["text"] and "الثلاثاء ٢٢ ديسمبر، ٤ العصر" in msg["text"]
    assert [b.data for b in msg["buttons"][0]] == [wl.accept_data(1), wl.decline_data(1)]
    assert await _statuses(session_factory) == {10: "offered", 11: "offered", 12: "offered", 13: "waiting"}
    async with session_factory() as s:
        ev = await s.scalar(select(Event).where(Event.type == "waitlist_offer_sent"))
        assert ev.appointment_id == appt_id and len(ev.payload["offers"]) == 3

    await wl.handle_freed_slot(ctx, event)  # same event again: nothing new
    assert len(ctx.messenger.sent) == 3


async def test_first_accept_wins_and_others_are_told(session_factory):
    appt_id, event = await _setup(session_factory)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    entry_ids = {m["chat_id"]: int(m["buttons"][0][0].data.split(":")[2]) for m in ctx.messenger.sent}

    reply = await wl.accept(ctx, waitlist_id=entry_ids[1001], chat_id=1001)
    assert reply.startswith("تم ✅") and "د. سارة" in reply
    late = await wl.accept(ctx, waitlist_id=entry_ids[1000], chat_id=1000)
    assert late == wl.TAKEN_TEXT

    assert await _statuses(session_factory) == {10: "waiting", 11: "booked", 12: "waiting", 13: "waiting"}
    assert {e["chat_id"] for e in ctx.messenger.edits} == {1000, 1002}
    assert all(e["text"] == wl.TAKEN_TEXT for e in ctx.messenger.edits)
    async with session_factory() as s:
        new = await s.scalar(select(Appointment).where(Appointment.status == "booked"))
        assert new.patient_id == 11 and new.source == "waitlist" and new.doctor_id == 1
        assert await s.scalar(select(func.count()).select_from(Event).where(Event.type == "waitlist_slot_filled")) == 1


async def test_someone_elses_button_is_refused(session_factory):
    _, event = await _setup(session_factory)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    assert await wl.accept(ctx, waitlist_id=1, chat_id=1001) == wl.GONE_TEXT
    assert (await _statuses(session_factory))[10] == "offered"


async def test_no_answer_in_15_minutes_moves_to_next_three(session_factory):
    _, event = await _setup(session_factory, waiting=5)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)

    ctx.now = lambda: NOW + timedelta(minutes=14)
    assert await wl.expire_offers(ctx) == 0
    ctx.now = lambda: NOW + timedelta(minutes=16)
    assert await wl.expire_offers(ctx) == 3

    assert sorted(m["chat_id"] for m in ctx.messenger.sent) == [1000, 1001, 1002, 1003, 1004]
    assert {e["text"] for e in ctx.messenger.edits} == {wl.EXPIRED_TEXT}
    assert await _statuses(session_factory) == {10: "waiting", 11: "waiting", 12: "waiting",
                                                13: "offered", 14: "offered"}
    # Second round also times out: nobody is left, the slot is given up.
    ctx.now = lambda: NOW + timedelta(minutes=40)
    await wl.expire_offers(ctx)
    async with session_factory() as s:
        unfilled = await s.scalar(select(Event).where(Event.type == "waitlist_slot_unfilled"))
        assert unfilled.payload["reason"] == "no_one_left"
    assert len(ctx.messenger.sent) == 5


async def test_all_decline_moves_on_at_once(session_factory):
    _, event = await _setup(session_factory, waiting=4)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    for m in list(ctx.messenger.sent):
        wid = int(m["buttons"][0][1].data.split(":")[2])
        assert await wl.decline(ctx, waitlist_id=wid, chat_id=m["chat_id"]) == wl.DECLINED_TEXT
    assert sorted(m["chat_id"] for m in ctx.messenger.sent) == [1000, 1001, 1002, 1003]


async def test_preferences_filter_who_is_offered(session_factory):
    # Slot is Tuesday (weekday 1) at 16:00 = afternoon.
    async with session_factory() as s:
        s.add_all([Patient(id=20, name="صباحي", telegram_chat_id=2000),
                   Patient(id=21, name="خميسي", telegram_chat_id=2001),
                   Patient(id=22, name="مناسب", telegram_chat_id=2002),
                   Patient(id=23, name="حشوة", telegram_chat_id=2003),
                   Patient(id=24, name="بلا تيليقرام")])
        await s.flush()
        await booking.join_waitlist(s, patient_id=20, service_id=1, preferred_period="morning")
        await booking.join_waitlist(s, patient_id=21, service_id=1, preferred_days=[3])
        await booking.join_waitlist(s, patient_id=23, service_id=2)  # 60 min, slot is 30
        await booking.join_waitlist(s, patient_id=24, service_id=1)
        await booking.join_waitlist(s, patient_id=1, service_id=1)  # the one who cancels
        await booking.join_waitlist(s, patient_id=22, service_id=1, preferred_days=[1], preferred_period="afternoon")
        appt = await booking.book_appointment(s, patient_id=1, service_id=1, doctor_id=1, starts_at=SLOT, now=NOW)
        await booking.cancel_appointment(s, patient_id=1, appointment_id=appt.id, now=NOW)
        await s.commit()
        event = await s.scalar(select(Event).where(Event.type == "appointment_cancelled"))
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    assert [m["chat_id"] for m in ctx.messenger.sent] == [2002]


async def test_no_match_is_recorded(session_factory):
    _, event = await _setup(session_factory, waiting=2, service_id=2)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    assert ctx.messenger.sent == []
    async with session_factory() as s:
        ev = await s.scalar(select(Event).where(Event.type == "waitlist_slot_unfilled"))
        assert ev.payload["reason"] == "no_match"


async def test_reschedule_frees_the_old_slot(session_factory):
    async with session_factory() as s:
        s.add(Patient(id=10, name="منتظر", telegram_chat_id=1000))
        await s.flush()
        await booking.join_waitlist(s, patient_id=10, service_id=1)
        appt = await booking.book_appointment(s, patient_id=1, service_id=1, doctor_id=1, starts_at=SLOT, now=NOW)
        await booking.reschedule_appointment(s, patient_id=1, appointment_id=appt.id,
                                             new_starts_at=SLOT + timedelta(hours=2), now=NOW)
        await s.commit()
        event = await s.scalar(select(Event).where(Event.type == "appointment_rescheduled"))
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    assert [m["chat_id"] for m in ctx.messenger.sent] == [1000]
    wid = int(ctx.messenger.sent[0]["buttons"][0][0].data.split(":")[2])
    assert (await wl.accept(ctx, waitlist_id=wid, chat_id=1000)).startswith("تم ✅")


async def test_slot_rebooked_by_reception_before_accept(session_factory):
    _, event = await _setup(session_factory, waiting=2)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    async with session_factory() as s:  # someone books the same time through the bot first
        await booking.book_appointment(s, patient_id=2, service_id=1, doctor_id=1, starts_at=SLOT, now=NOW)
        await s.commit()
    [offer] = ctx.messenger.to(1000)  # offers go out concurrently, so their order varies
    wid = int(offer["buttons"][0][0].data.split(":")[2])
    assert await wl.accept(ctx, waitlist_id=wid, chat_id=1000) == wl.TAKEN_TEXT
    assert set((await _statuses(session_factory)).values()) == {"waiting"}
    assert [e["chat_id"] for e in ctx.messenger.edits] == [1001]


async def test_slot_too_soon_is_not_offered(session_factory):
    _, event = await _setup(session_factory, waiting=1)
    ctx = _ctx(session_factory, now=datetime(2026, 12, 22, 12, 45, tzinfo=timezone.utc))  # 15:45 Riyadh
    await wl.handle_freed_slot(ctx, event)
    assert ctx.messenger.sent == []


async def test_opener_falls_back_when_model_fails_or_invents_numbers(session_factory):
    ctx = _ctx(session_factory, model=failing_model())
    assert await llm.offer_opener(ctx, patient_name="أحمد", service_name="تنظيف") == \
        "هلا أحمد 👋 فضى موعد تنظيف اللي كنت تنتظره!"
    ctx.model = model_returning("موعدك الساعة ٥ العصر")
    assert "الساعة" not in await llm.offer_opener(ctx, patient_name="أحمد", service_name="تنظيف")


@pytest.mark.parametrize("text,expected", [("أبيه", "accept"), ("ايه", "accept"), ("لا", "decline"),
                                           ("ما يناسبني", "decline")])
async def test_typed_answers_by_keyword(session_factory, text, expected):
    ctx = _ctx(session_factory, model=failing_model())
    assert await llm.read_answer(ctx, text) == expected


async def test_typed_answers_by_model(session_factory):
    ctx = _ctx(session_factory, model=model_returning("accept"))
    assert await llm.read_answer(ctx, "والله يناسبني احجزه لي الله يعافيك") == "accept"
    ctx.model = failing_model()
    assert await llm.read_answer(ctx, "كم السعر؟") == "unclear"


async def test_three_accept_at_the_same_moment_only_one_wins(session_factory):
    import asyncio

    _, event = await _setup(session_factory, waiting=3)
    ctx = _ctx(session_factory)
    await wl.handle_freed_slot(ctx, event)
    taps = [(int(m["buttons"][0][0].data.split(":")[2]), m["chat_id"]) for m in ctx.messenger.sent]
    replies = await asyncio.gather(*(wl.accept(ctx, waitlist_id=w, chat_id=c) for w, c in taps))
    assert sum(r.startswith("تم ✅") for r in replies) == 1
    assert sum(r == wl.TAKEN_TEXT for r in replies) == 2
    async with session_factory() as s:
        assert await s.scalar(select(func.count()).select_from(Appointment).where(Appointment.status == "booked")) == 1
