import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.models import Appointment, Event, Waitlist
from app.services import booking
from app.services.booking import BookingError
from tests.conftest import NOW

TUE = date(2026, 12, 22)
FRI = date(2026, 12, 25)


def local(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=booking.clinic_tz())


async def test_free_slots_start_at_opening(session):
    slots = await booking.find_free_slots(session, service_id=1, date_from=TUE, now=NOW, limit=50)
    assert slots[0].starts_at == local(2026, 12, 22, 16)
    # 2 doctors x 12 half-hour slots between 16:00 and 22:00
    assert len(slots) == 24
    assert slots[-1].starts_at == local(2026, 12, 22, 21, 30)


async def test_long_service_must_end_before_closing(session):
    slots = await booking.find_free_slots(session, service_id=2, date_from=TUE, doctor_id=1, now=NOW, limit=50)
    assert slots[-1].starts_at == local(2026, 12, 22, 21)


async def test_part_of_day_and_weekend(session):
    evening = await booking.find_free_slots(session, service_id=1, date_from=TUE, part_of_day="evening", now=NOW)
    assert all(s.starts_at.hour >= 18 for s in evening)
    morning = await booking.find_free_slots(session, service_id=1, date_from=TUE, part_of_day="morning", now=NOW)
    assert morning == []
    assert await booking.find_free_slots(session, service_id=1, date_from=FRI, now=NOW) == []


async def test_today_skips_past_and_too_soon(session):
    now = datetime(2026, 12, 21, 16, 10, tzinfo=booking.clinic_tz())  # Monday 16:10 local
    slots = await booking.find_free_slots(session, service_id=1, date_from=now.date(), now=now, limit=50)
    assert slots[0].starts_at == local(2026, 12, 21, 17)


async def test_book_then_slot_disappears_and_double_book_fails(session):
    start = local(2026, 12, 22, 16)
    appt = await booking.book_appointment(session, patient_id=1, service_id=2, doctor_id=1, starts_at=start, now=NOW)
    await session.commit()
    assert appt.ends_at - appt.starts_at == timedelta(minutes=60)

    slots = await booking.find_free_slots(session, service_id=1, date_from=TUE, doctor_id=1, now=NOW, limit=50)
    starts = {s.starts_at for s in slots}
    assert local(2026, 12, 22, 16) not in starts and local(2026, 12, 22, 16, 30) not in starts
    assert local(2026, 12, 22, 17) in starts

    for t in (start, local(2026, 12, 22, 16, 30)):  # same start, and an overlap
        with pytest.raises(BookingError) as e:
            await booking.book_appointment(session, patient_id=2, service_id=1, doctor_id=1, starts_at=t, now=NOW)
        assert e.value.code == "slot_taken"
        await session.rollback()

    events = (await session.scalars(select(Event).where(Event.type == "appointment_booked"))).all()
    assert len(events) == 1 and events[0].payload["doctor_name"] == "د. سارة"


@pytest.mark.parametrize(
    "start,code",
    [
        (local(2026, 12, 25, 17), "outside_working_hours"),  # Friday
        (local(2026, 12, 22, 21, 30), "outside_working_hours"),  # 60 min past closing
        (local(2026, 12, 22, 12), "outside_working_hours"),
        (local(2026, 12, 21, 11), "too_soon_or_past"),
        (local(2027, 3, 1, 17), "too_far_ahead"),
    ],
)
async def test_booking_rules(session, start, code):
    with pytest.raises(BookingError) as e:
        await booking.book_appointment(session, patient_id=1, service_id=2, doctor_id=1, starts_at=start, now=NOW)
    assert e.value.code == code


async def test_concurrent_booking_only_one_wins(session_factory):
    start = local(2026, 12, 22, 18)

    async def attempt(pid):
        async with session_factory() as s:
            try:
                await booking.book_appointment(s, patient_id=pid, service_id=1, doctor_id=2, starts_at=start, now=NOW)
                await s.commit()
                return "ok"
            except BookingError as e:
                await s.rollback()
                return e.code

    results = await asyncio.gather(attempt(1), attempt(2))
    assert sorted(results) == ["ok", "slot_taken"]


async def test_cancel_frees_slot_and_emits_event(session):
    start = local(2026, 12, 22, 19)
    appt = await booking.book_appointment(session, patient_id=1, service_id=1, doctor_id=1, starts_at=start, now=NOW)
    await session.commit()
    appt_id = appt.id

    with pytest.raises(BookingError) as e:
        await booking.cancel_appointment(session, patient_id=2, appointment_id=appt_id, now=NOW)
    assert e.value.code == "appointment_not_found"
    await session.rollback()

    await booking.cancel_appointment(session, patient_id=1, appointment_id=appt_id, reason="مشغول", now=NOW)
    await session.commit()
    ev = await session.scalar(select(Event).where(Event.type == "appointment_cancelled"))
    assert ev.appointment_id == appt_id and ev.payload["reason"] == "مشغول"
    assert ev.payload["starts_at"].startswith("2026-12-22T19:00")

    with pytest.raises(BookingError) as e:
        await booking.cancel_appointment(session, patient_id=1, appointment_id=appt_id, now=NOW)
    assert e.value.code == "appointment_not_active"
    await session.rollback()
    # slot can be booked again
    await booking.book_appointment(session, patient_id=2, service_id=1, doctor_id=1, starts_at=start, now=NOW)
    await session.commit()


async def test_reschedule_moves_and_failure_keeps_old(session):
    appt = await booking.book_appointment(
        session, patient_id=1, service_id=1, doctor_id=1, starts_at=local(2026, 12, 22, 17), now=NOW
    )
    blocker = await booking.book_appointment(
        session, patient_id=2, service_id=1, doctor_id=1, starts_at=local(2026, 12, 23, 17), now=NOW
    )
    await session.commit()
    appt_id, blocker_id = appt.id, blocker.id

    with pytest.raises(BookingError):
        await booking.reschedule_appointment(
            session, patient_id=1, appointment_id=appt_id, new_starts_at=local(2026, 12, 23, 17), now=NOW
        )
    await session.rollback()
    assert (await session.get(Appointment, appt_id)).status == "booked"

    # moving 30 minutes later on the same doctor overlaps nothing but itself
    old, new = await booking.reschedule_appointment(
        session, patient_id=1, appointment_id=appt_id, new_starts_at=local(2026, 12, 22, 17, 30), now=NOW
    )
    await session.commit()
    assert old.status == "cancelled" and new.status == "booked" and new.id not in (appt_id, blocker_id)
    ev = await session.scalar(select(Event).where(Event.type == "appointment_rescheduled"))
    assert ev.payload["old"]["appointment_id"] == appt_id and ev.payload["new"]["appointment_id"] == new.id

    up = await booking.upcoming_appointments(session, patient_id=1, now=NOW)
    assert [a.id for a, _, _ in up] == [new.id]


async def test_waitlist_positions_and_no_duplicates(session):
    a = await booking.join_waitlist(session, patient_id=1, service_id=1, preferred_period="evening")
    b = await booking.join_waitlist(session, patient_id=2, service_id=1)
    again = await booking.join_waitlist(session, patient_id=1, service_id=1, preferred_days=[1])
    await session.commit()
    assert (a.position, b.position) == (1, 2)
    assert again.id == a.id and again.preferred_days == [1]
    assert len((await session.scalars(select(Waitlist))).all()) == 2


async def test_register_patient_once(session):
    p, created = await booking.get_or_register_patient(session, telegram_chat_id=999, name="فهد")
    p2, created2 = await booking.get_or_register_patient(session, telegram_chat_id=999, name="غيره")
    await session.commit()
    assert created and not created2 and p.id == p2.id and p2.name == "فهد"


async def test_service_limited_to_its_doctors(session):
    slots = await booking.find_free_slots(session, service_id=3, date_from=TUE, now=NOW, limit=50)
    assert slots and {s.doctor_id for s in slots} == {2}
    with pytest.raises(BookingError) as e:
        await booking.book_appointment(
            session, patient_id=1, service_id=3, doctor_id=1, starts_at=local(2026, 12, 22, 17), now=NOW
        )
    assert e.value.code == "doctor_does_not_offer_service"


async def test_inactive_doctor_never_offered(session):
    slots = await booking.find_free_slots(session, service_id=1, date_from=TUE, now=NOW, limit=100)
    assert 3 not in {s.doctor_id for s in slots}
    with pytest.raises(BookingError) as e:
        await booking.book_appointment(
            session, patient_id=1, service_id=1, doctor_id=3, starts_at=local(2026, 12, 22, 17), now=NOW
        )
    assert e.value.code == "doctor_not_found"


async def test_earliest_time_reaches_late_slots(session):
    from datetime import time
    slots = await booking.find_free_slots(session, service_id=1, date_from=TUE, earliest_time=time(21), now=NOW)
    assert [s.starts_at for s in slots] == [local(2026, 12, 22, 21)] * 2 + [local(2026, 12, 22, 21, 30)] * 2
