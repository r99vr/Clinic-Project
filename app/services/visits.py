"""What happens at the front desk when a visit ends."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, Event, Patient, Service
from app.services.booking import ACTIVE_STATUSES, BookingError, now_utc, to_local

AGENT = "dashboard"


async def complete_visit(session: AsyncSession, appointment_id: int, *, now: datetime | None = None) -> Appointment:
    """Mark a visit as done and write `visit_completed`, which the payment agent listens to.

    Any of today's visits can be ended, even a little before its time; later days can't.
    The caller commits.
    """
    now = now or now_utc()
    appt = await session.scalar(select(Appointment).where(Appointment.id == appointment_id).with_for_update())
    if appt is None:
        raise BookingError("appointment_not_found", "No such appointment")
    if appt.status not in ACTIVE_STATUSES:
        raise BookingError("appointment_not_active", f"Appointment is {appt.status}")
    if to_local(appt.starts_at).date() > to_local(now).date():
        raise BookingError("appointment_in_future", "This visit is on a later day")

    appt.status = "completed"
    patient = await session.get(Patient, appt.patient_id)
    service = await session.get(Service, appt.service_id)
    visit_day = to_local(appt.starts_at).date()
    if patient.last_visit_at is None or patient.last_visit_at <= visit_day:
        patient.last_visit_at = visit_day
        if service.recall_days:
            patient.next_recall_date = visit_day + timedelta(days=service.recall_days)
    session.add(
        Event(type="visit_completed", agent=AGENT, patient_id=appt.patient_id, appointment_id=appt.id, payload={})
    )
    return appt
