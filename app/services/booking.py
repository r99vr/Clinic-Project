"""Booking logic used by the reception agent (and later by the dashboard).

The functions here only `flush()`; the caller owns the transaction and commits.
Times are stored in UTC and shown in the clinic's local time zone.

Guesses (marked [GUESS]) are first-version choices that the clinic owner may
want to change; they are collected at the top so they are easy to find.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db.models import Appointment, Doctor, Event, Patient, Service, Waitlist

AGENT = "reception"
ACTIVE_STATUSES = ("booked", "confirmed")

# [GUESS] Slots start every 30 minutes, whatever the service length.
SLOT_STEP = timedelta(minutes=30)
# [GUESS] A slot must start at least 30 minutes from now to be bookable.
MIN_LEAD = timedelta(minutes=30)
# [GUESS] Patients can book up to 30 days ahead.
MAX_DAYS_AHEAD = 30
# [GUESS] Parts of the day, in clinic-local hours [start, end).
# "العصر" maps to afternoon. The clinic opens 16:00, so morning is usually empty.
PARTS_OF_DAY: dict[str, tuple[int, int]] = {
    "morning": (6, 12),
    "afternoon": (12, 18),
    "evening": (18, 24),
}
PartOfDay = Literal["morning", "afternoon", "evening"]


def clinic_tz() -> ZoneInfo:
    return ZoneInfo(settings.clinic_timezone)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime) -> datetime:
    """Naive datetimes are read as clinic-local time."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=clinic_tz())
    return dt.astimezone(timezone.utc)


def to_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:  # some drivers hand back naive UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(clinic_tz())


class BookingError(Exception):
    """A booking rule was broken. `code` is stable and meant for the agent."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Slot:
    doctor_id: int
    doctor_name: str
    starts_at: datetime  # aware, clinic-local

    def as_dict(self) -> dict:
        return {
            "doctor_id": self.doctor_id,
            "doctor_name": self.doctor_name,
            "starts_at": self.starts_at.isoformat(timespec="minutes"),
        }


# ---------------------------------------------------------------- helpers


def _emit(
    session: AsyncSession,
    type_: str,
    *,
    patient_id: int | None,
    appointment_id: int | None = None,
    payload: dict | None = None,
    agent: str = AGENT,
) -> None:
    session.add(
        Event(
            type=type_,
            agent=agent,
            patient_id=patient_id,
            appointment_id=appointment_id,
            payload=payload or {},
        )
    )


def _overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def _within_hours(doctor: Doctor, start_local: datetime, end_local: datetime) -> bool:
    if start_local.weekday() not in (doctor.work_days or []):
        return False
    if start_local.date() != (end_local - timedelta(microseconds=1)).date():
        return False
    day_start = datetime.combine(start_local.date(), doctor.work_start, start_local.tzinfo)
    if doctor.work_end == time(0, 0):
        day_end = day_start.replace(hour=0, minute=0) + timedelta(days=1)
    else:
        day_end = datetime.combine(start_local.date(), doctor.work_end, start_local.tzinfo)
    return day_start <= start_local and end_local <= day_end


def _allowed_doctor_ids(service: Service) -> list[int] | None:
    """Doctors who can do this service; None means any active doctor.

    Read with getattr so this works before and after `Service.doctor_ids` exists.
    """
    ids = getattr(service, "doctor_ids", None)
    return list(ids) if ids else None


async def _get_service(session: AsyncSession, service_id: int) -> Service:
    service = await session.get(Service, service_id)
    if service is None:
        raise BookingError("service_not_found", f"No service with id {service_id}")
    return service


async def _busy_intervals(
    session: AsyncSession, doctor_ids: list[int], start: datetime, end: datetime
) -> dict[int, list[tuple[datetime, datetime]]]:
    rows = await session.execute(
        select(Appointment.doctor_id, Appointment.starts_at, Appointment.ends_at).where(
            Appointment.doctor_id.in_(doctor_ids),
            Appointment.status.in_(ACTIVE_STATUSES),
            Appointment.starts_at < end,
            Appointment.ends_at > start,
        )
    )
    busy: dict[int, list[tuple[datetime, datetime]]] = {d: [] for d in doctor_ids}
    for doctor_id, s, e in rows:
        busy[doctor_id].append((as_utc_db(s), as_utc_db(e)))
    return busy


def as_utc_db(dt: datetime) -> datetime:
    """Datetimes read back from the database: naive means UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


# ---------------------------------------------------------------- catalogue


async def list_services(session: AsyncSession) -> list[Service]:
    return list((await session.scalars(select(Service).order_by(Service.id))).all())


async def list_doctors(session: AsyncSession) -> list[Doctor]:
    return list((await session.scalars(select(Doctor).where(Doctor.is_active.is_(True)).order_by(Doctor.id))).all())


# ---------------------------------------------------------------- patients


# Shown on the dashboard until the patient tells the bot their name.
UNNAMED_PATIENT = "مراجع جديد"


async def get_or_register_patient(session: AsyncSession, *, telegram_chat_id: int) -> tuple[Patient, bool]:
    """The Telegram profile name is never used: it is often a nickname. The bot asks instead."""
    patient = await session.scalar(select(Patient).where(Patient.telegram_chat_id == telegram_chat_id))
    if patient is not None:
        return patient, False
    patient = Patient(name=UNNAMED_PATIENT, name_confirmed=False, telegram_chat_id=telegram_chat_id)
    session.add(patient)
    await session.flush()
    _emit(session, "patient_registered", patient_id=patient.id)
    return patient, True


async def update_patient_contact(
    session: AsyncSession, *, patient_id: int, name: str | None = None, phone: str | None = None
) -> Patient:
    patient = await session.get(Patient, patient_id)
    if patient is None:
        raise BookingError("patient_not_found")
    if name is not None:
        name = " ".join(name.split())[:120]
        if not any(ch.isalpha() for ch in name):
            raise BookingError("invalid_name", "Ask the patient for their real name")
        patient.name = name
        patient.name_confirmed = True
    if phone:
        patient.phone = phone.strip()[:20]
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:  # phone is unique
        raise BookingError("phone_already_registered", "That number belongs to another patient") from exc
    return patient


# ---------------------------------------------------------------- slots


async def find_free_slots(
    session: AsyncSession,
    *,
    service_id: int,
    date_from: date,
    date_to: date | None = None,
    doctor_id: int | None = None,
    part_of_day: PartOfDay | None = None,
    earliest_time: time | None = None,
    limit: int = 8,
    now: datetime | None = None,
) -> list[Slot]:
    """Free start times for a service, earliest first, in clinic-local time.

    `earliest_time` (clinic-local) skips slots that start before it on each day,
    so a patient who asks for 9 pm sees 9 pm and not the first 8 slots after opening.
    """
    now = now or now_utc()
    tz = clinic_tz()
    today_local = now.astimezone(tz).date()
    date_from = max(date_from, today_local)
    date_to = date_to or date_from
    last_day = today_local + timedelta(days=MAX_DAYS_AHEAD)
    date_to = min(date_to, last_day)
    if date_to < date_from:
        return []

    service = await _get_service(session, service_id)
    duration = timedelta(minutes=service.duration_minutes)

    query = select(Doctor).where(Doctor.is_active.is_(True)).order_by(Doctor.id)
    if doctor_id is not None:
        query = query.where(Doctor.id == doctor_id)
    allowed = _allowed_doctor_ids(service)
    if allowed is not None:
        query = query.where(Doctor.id.in_(allowed))
    doctors = list((await session.scalars(query)).all())
    if not doctors:
        return []

    range_start = datetime.combine(date_from, time.min, tz).astimezone(timezone.utc)
    range_end = datetime.combine(date_to + timedelta(days=1), time.min, tz).astimezone(timezone.utc)
    busy = await _busy_intervals(session, [d.id for d in doctors], range_start, range_end)

    hours = PARTS_OF_DAY.get(part_of_day) if part_of_day else None
    earliest = now + MIN_LEAD
    slots: list[Slot] = []
    day = date_from
    while day <= date_to:
        for doctor in doctors:
            if day.weekday() not in (doctor.work_days or []):
                continue
            start = datetime.combine(day, doctor.work_start, tz)
            while True:
                end = start + duration
                if not _within_hours(doctor, start, end):
                    break
                if (hours and not (hours[0] <= start.hour < hours[1])) or (
                    earliest_time is not None and start.time() < earliest_time
                ):
                    start += SLOT_STEP
                    continue
                s_utc, e_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
                if s_utc >= earliest and not any(
                    _overlaps(s_utc, e_utc, b0, b1) for b0, b1 in busy[doctor.id]
                ):
                    slots.append(Slot(doctor.id, doctor.name, start))
                start += SLOT_STEP
        day += timedelta(days=1)

    slots.sort(key=lambda s: (s.starts_at, s.doctor_id))
    return slots[:limit]


# ---------------------------------------------------------------- booking


async def _create_appointment(
    session: AsyncSession,
    *,
    patient_id: int,
    service: Service,
    doctor_id: int,
    starts_at: datetime,
    now: datetime,
    source: str,
) -> Appointment:
    # Lock the doctor row so two patients can't grab overlapping slots at once.
    doctor = await session.scalar(select(Doctor).where(Doctor.id == doctor_id).with_for_update())
    if doctor is None or not doctor.is_active:
        raise BookingError("doctor_not_found", f"No doctor with id {doctor_id}")
    allowed = _allowed_doctor_ids(service)
    if allowed is not None and doctor.id not in allowed:
        raise BookingError("doctor_does_not_offer_service", f"{doctor.name} does not do {service.name}")

    start_utc = as_utc(starts_at)
    end_utc = start_utc + timedelta(minutes=service.duration_minutes)
    if start_utc < now + MIN_LEAD:
        raise BookingError("too_soon_or_past", "Slot is in the past or too close to now")
    if start_utc.astimezone(clinic_tz()).date() > now.astimezone(clinic_tz()).date() + timedelta(
        days=MAX_DAYS_AHEAD
    ):
        raise BookingError("too_far_ahead", f"Bookings open {MAX_DAYS_AHEAD} days ahead")
    if not _within_hours(doctor, to_local(start_utc), to_local(end_utc)):
        raise BookingError("outside_working_hours", "Doctor does not work at that time")
    busy = await _busy_intervals(session, [doctor.id], start_utc, end_utc)
    if busy[doctor.id]:
        raise BookingError("slot_taken", "That time was just taken")

    appt = Appointment(
        patient_id=patient_id,
        doctor_id=doctor.id,
        service_id=service.id,
        starts_at=start_utc,
        ends_at=end_utc,
        status="booked",
        source=source,
    )
    session.add(appt)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise BookingError("slot_taken", "That time was just taken") from exc
    return appt


def _appt_payload(appt: Appointment, service: Service | None = None, doctor: Doctor | None = None) -> dict:
    data = {
        "appointment_id": appt.id,
        "doctor_id": appt.doctor_id,
        "service_id": appt.service_id,
        "starts_at": to_local(appt.starts_at).isoformat(timespec="minutes"),
        "ends_at": to_local(appt.ends_at).isoformat(timespec="minutes"),
    }
    if service is not None:
        data["service_name"] = service.name
    if doctor is not None:
        data["doctor_name"] = doctor.name
    return data


async def book_appointment(
    session: AsyncSession,
    *,
    patient_id: int,
    service_id: int,
    doctor_id: int,
    starts_at: datetime,
    source: str = "telegram",
    now: datetime | None = None,
    agent: str = AGENT,
) -> Appointment:
    now = now or now_utc()
    service = await _get_service(session, service_id)
    appt = await _create_appointment(
        session,
        patient_id=patient_id,
        service=service,
        doctor_id=doctor_id,
        starts_at=starts_at,
        now=now,
        source=source,
    )
    doctor = await session.get(Doctor, doctor_id)
    _emit(
        session,
        "appointment_booked",
        patient_id=patient_id,
        appointment_id=appt.id,
        payload={**_appt_payload(appt, service, doctor), "source": source},
        agent=agent,
    )
    await session.flush()
    return appt


async def _get_own_active(session: AsyncSession, patient_id: int, appointment_id: int, now: datetime) -> Appointment:
    appt = await session.scalar(
        select(Appointment).where(Appointment.id == appointment_id).with_for_update()
    )
    if appt is None or appt.patient_id != patient_id:
        raise BookingError("appointment_not_found", "No such appointment for this patient")
    if appt.status not in ACTIVE_STATUSES:
        raise BookingError("appointment_not_active", f"Appointment is {appt.status}")
    if as_utc_db(appt.starts_at) <= now:
        raise BookingError("appointment_in_past", "Appointment already started or passed")
    return appt


async def cancel_appointment(
    session: AsyncSession,
    *,
    patient_id: int,
    appointment_id: int,
    reason: str | None = None,
    now: datetime | None = None,
    agent: str = AGENT,
    source: str | None = None,
) -> Appointment:
    """`agent`/`source` say who cancelled (e.g. agent="reminder", source="reminder_button")."""
    now = now or now_utc()
    appt = await _get_own_active(session, patient_id, appointment_id, now)
    appt.status = "cancelled"
    await session.flush()
    payload = _appt_payload(appt)
    if reason:
        payload["reason"] = reason[:500]
    if source:
        payload["source"] = source
    # The waitlist agent listens for this event to offer the freed slot.
    _emit(
        session,
        "appointment_cancelled",
        patient_id=patient_id,
        appointment_id=appt.id,
        payload=payload,
        agent=agent,
    )
    await session.flush()
    return appt


async def reschedule_appointment(
    session: AsyncSession,
    *,
    patient_id: int,
    appointment_id: int,
    new_starts_at: datetime,
    doctor_id: int | None = None,
    now: datetime | None = None,
) -> tuple[Appointment, Appointment]:
    """Cancel the old appointment and book the new one in the same transaction.

    Returns (old, new). If the new slot fails, the caller's rollback keeps the old one.
    """
    now = now or now_utc()
    old = await _get_own_active(session, patient_id, appointment_id, now)
    service = await _get_service(session, old.service_id)
    old.status = "cancelled"
    await session.flush()
    new = await _create_appointment(
        session,
        patient_id=patient_id,
        service=service,
        doctor_id=doctor_id or old.doctor_id,
        starts_at=new_starts_at,
        now=now,
        source=old.source or "telegram",
    )
    new_doctor = await session.get(Doctor, new.doctor_id)
    # [GUESS] One event carries both slots. The waitlist agent should treat
    # `old` as a freed slot, the same as appointment_cancelled.
    _emit(
        session,
        "appointment_rescheduled",
        patient_id=patient_id,
        appointment_id=new.id,
        payload={"old": _appt_payload(old), "new": _appt_payload(new, service, new_doctor)},
    )
    await session.flush()
    return old, new


async def upcoming_appointments(
    session: AsyncSession, *, patient_id: int, now: datetime | None = None
) -> list[tuple[Appointment, Service, Doctor]]:
    now = now or now_utc()
    rows = await session.execute(
        select(Appointment, Service, Doctor)
        .join(Service, Service.id == Appointment.service_id)
        .join(Doctor, Doctor.id == Appointment.doctor_id)
        .where(
            Appointment.patient_id == patient_id,
            Appointment.status.in_(ACTIVE_STATUSES),
            Appointment.starts_at > now,
        )
        .order_by(Appointment.starts_at)
    )
    return [tuple(r) for r in rows.all()]  # type: ignore[misc]


# ---------------------------------------------------------------- waitlist


async def join_waitlist(
    session: AsyncSession,
    *,
    patient_id: int,
    service_id: int,
    preferred_days: list[int] | None = None,
    preferred_period: PartOfDay | None = None,
) -> Waitlist:
    await _get_service(session, service_id)
    existing = await session.scalar(
        select(Waitlist).where(
            Waitlist.patient_id == patient_id,
            Waitlist.service_id == service_id,
            Waitlist.status == "waiting",
        )
    )
    if existing is not None:
        existing.preferred_days = preferred_days
        existing.preferred_period = preferred_period
        await session.flush()
        return existing
    last = await session.scalar(select(func.max(Waitlist.position)).where(Waitlist.status == "waiting"))
    entry = Waitlist(
        patient_id=patient_id,
        service_id=service_id,
        preferred_days=preferred_days,
        preferred_period=preferred_period,
        position=(last or 0) + 1,
        status="waiting",
    )
    session.add(entry)
    await session.flush()
    _emit(
        session,
        "waitlist_joined",
        patient_id=patient_id,
        payload={
            "waitlist_id": entry.id,
            "service_id": service_id,
            "position": entry.position,
            "preferred_days": preferred_days,
            "preferred_period": preferred_period,
        },
    )
    await session.flush()
    return entry
