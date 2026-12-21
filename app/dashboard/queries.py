"""Read-only queries behind the staff dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Appointment, Doctor, Event, Invoice, Patient, Service
from app.services.booking import as_utc_db, clinic_tz, now_utc, to_local

# Appointments the agents brought back, by appointments.source.
# waitlist = a cancelled slot refilled from the waitlist; recall / plan_followup are
# bookings made from the recall and treatment-plan agents' messages.
RECOVERED_SOURCES = {
    "waitlist": "تعبئة المواعيد الملغاة",
    "recall": "مرضى رجعوا للمراجعة",
    "plan_followup": "خطط علاج اكتملت",
}
UNPAID_RECOVERED = ("payment_reminder", "فواتير انسددت بعد التذكير")
RECOVERED_WINDOW_DAYS = 30
FEED_LIMIT = 60


def local_day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), tzinfo=clinic_tz())
    return start, start + timedelta(days=1)


def today_local(now: datetime | None = None) -> date:
    return to_local(now or now_utc()).date()


def _hm(t: time) -> str:
    return t.strftime("%H:%M")


async def today(session: AsyncSession, now: datetime | None = None) -> dict:
    now = now or now_utc()
    day = today_local(now)
    start, end = local_day_bounds(day)
    doctors = (
        await session.scalars(select(Doctor).where(Doctor.is_active.is_(True)).order_by(Doctor.id))
    ).all()
    rows = (
        await session.execute(
            select(Appointment, Patient.name, Service.name, Service.price_sar, Invoice.status)
            .join(Patient, Patient.id == Appointment.patient_id)
            .join(Service, Service.id == Appointment.service_id)
            .outerjoin(Invoice, Invoice.appointment_id == Appointment.id)
            .where(Appointment.starts_at >= start, Appointment.starts_at < end)
            .order_by(Appointment.starts_at)
        )
    ).all()
    appts = [
        {
            "id": a.id,
            "doctor_id": a.doctor_id,
            "patient": patient,
            "service": service,
            "price_sar": float(price),
            "starts_at": to_local(a.starts_at).isoformat(timespec="minutes"),
            "ends_at": to_local(a.ends_at).isoformat(timespec="minutes"),
            "status": a.status,
            "source": a.source,
            "invoice_status": invoice_status,
        }
        for a, patient, service, price, invoice_status in rows
    ]
    active = [a for a in appts if a["status"] in ("booked", "confirmed", "completed")]
    return {
        "date": day.isoformat(),
        "now": to_local(now).isoformat(timespec="seconds"),
        "doctors": [
            {
                "id": d.id,
                "name": d.name,
                "specialty": d.specialty,
                "works_today": day.weekday() in (d.work_days or []),
                "work_start": _hm(d.work_start),
                "work_end": _hm(d.work_end),
            }
            for d in doctors
        ],
        "appointments": appts,
        "summary": {
            "total": len(active),
            "confirmed": sum(a["status"] == "confirmed" for a in appts),
            "booked": sum(a["status"] == "booked" for a in appts),
            "completed": sum(a["status"] == "completed" for a in appts),
            "cancelled": sum(a["status"] == "cancelled" for a in appts),
            "no_show": sum(a["status"] == "no_show" for a in appts),
            "expected_sar": sum(a["price_sar"] for a in active),
        },
    }


@dataclass
class _Bucket:
    key: str
    label: str
    count: int = 0
    amount: Decimal = Decimal(0)
    today_amount: Decimal = Decimal(0)


async def recovered(session: AsyncSession, now: datetime | None = None) -> dict:
    """Money the agents brought back in the last 30 days (and today)."""
    now = now or now_utc()
    since = now - timedelta(days=RECOVERED_WINDOW_DAYS)
    today_start, _ = local_day_bounds(today_local(now))
    buckets = {k: _Bucket(k, label) for k, label in RECOVERED_SOURCES.items()}
    pay_key, pay_label = UNPAID_RECOVERED
    buckets[pay_key] = _Bucket(pay_key, pay_label)

    # Count a recovered booking by when it was made, unless it was cancelled again.
    rows = (
        await session.execute(
            select(Appointment.source, Appointment.created_at, Service.price_sar)
            .join(Service, Service.id == Appointment.service_id)
            .where(
                Appointment.source.in_(RECOVERED_SOURCES),
                Appointment.status != "cancelled",
                Appointment.created_at >= since,
            )
        )
    ).all()
    for source, created_at, price in rows:
        b = buckets[source]
        b.count += 1
        b.amount += price
        if as_utc_db(created_at) >= today_start:
            b.today_amount += price

    paid = (
        await session.execute(
            select(Invoice.amount_sar, Invoice.paid_at).where(
                Invoice.status == "paid",
                Invoice.reminder_sent_at.is_not(None),
                Invoice.paid_at >= since,
            )
        )
    ).all()
    for amount, paid_at in paid:
        b = buckets[pay_key]
        b.count += 1
        b.amount += amount
        if as_utc_db(paid_at) >= today_start:
            b.today_amount += amount

    items = list(buckets.values())
    return {
        "window_days": RECOVERED_WINDOW_DAYS,
        "total_sar": float(sum(b.amount for b in items)),
        "today_sar": float(sum(b.today_amount for b in items)),
        "count": sum(b.count for b in items),
        "items": [
            {"key": b.key, "label": b.label, "count": b.count, "amount_sar": float(b.amount)}
            for b in items
        ],
    }


async def events_after(session: AsyncSession, after_id: int = 0, limit: int = FEED_LIMIT) -> list[dict]:
    """Events newer than `after_id`, oldest first. With after_id=0: the latest `limit`."""
    q = (
        select(Event, Patient.name, Service.name, Doctor.name, Appointment.starts_at)
        .outerjoin(Patient, Patient.id == Event.patient_id)
        .outerjoin(Appointment, Appointment.id == Event.appointment_id)
        .outerjoin(Service, Service.id == Appointment.service_id)
        .outerjoin(Doctor, Doctor.id == Appointment.doctor_id)
    )
    if after_id:
        q = q.where(Event.id > after_id).order_by(Event.id).limit(limit)
        rows = (await session.execute(q)).all()
    else:
        q = q.order_by(Event.id.desc()).limit(limit)
        rows = list(reversed((await session.execute(q)).all()))
    return [
        {
            "id": e.id,
            "type": e.type,
            "agent": e.agent,
            "patient": patient,
            "appointment_id": e.appointment_id,
            "service": service,
            "doctor": doctor,
            "starts_at": to_local(starts_at).isoformat(timespec="minutes") if starts_at else None,
            "payload": e.payload or {},
            "created_at": to_local(e.created_at).isoformat(timespec="seconds"),
        }
        for e, patient, service, doctor, starts_at in rows
    ]


async def latest_event_id(session: AsyncSession) -> int:
    return (await session.scalar(select(func.max(Event.id)))) or 0


