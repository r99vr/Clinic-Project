"""Read-only queries behind the staff dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.waitlist.service import OFFER_TIMEOUT
from app.db.models import (
    Appointment,
    Conversation,
    Doctor,
    Event,
    Invoice,
    Patient,
    Review,
    Service,
    TreatmentPlan,
    Waitlist,
)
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

# The seven agents, by events.agent.
AGENTS = ("reception", "reminder", "waitlist", "payment", "reviews", "recall", "plan_followup")
# Bookkeeping events the dashboard never shows (keep in step with `hidden` in web/src/events.ts).
HIDDEN_EVENTS = ("invoice_created", "review_skipped")
# Chains: look this far back for appointments with recent activity, and show this many.
CHAIN_LOOKBACK = 400
CHAIN_LIMIT = 8
CHAT_LIMIT = 15
CHAT_MESSAGES = 40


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


def _events_query() -> Select:
    return (
        select(Event, Patient.name, Service.name, Doctor.name, Appointment.starts_at)
        .outerjoin(Patient, Patient.id == Event.patient_id)
        .outerjoin(Appointment, Appointment.id == Event.appointment_id)
        .outerjoin(Service, Service.id == Appointment.service_id)
        .outerjoin(Doctor, Doctor.id == Appointment.doctor_id)
    )


async def _event_rows(session: AsyncSession, query: Select) -> list[dict]:
    rows = (await session.execute(query)).all()
    # What a refilled slot is worth: the price of the booking that replaced the cancelled one.
    new_ids = {(e.payload or {}).get("new_appointment_id") for e, *_ in rows if e.type == "waitlist_slot_filled"}
    new_ids.discard(None)
    refilled: dict[int, float] = {}
    if new_ids:
        prices = await session.execute(
            select(Appointment.id, Service.price_sar)
            .join(Service, Service.id == Appointment.service_id)
            .where(Appointment.id.in_(new_ids), Appointment.status != "cancelled")
        )
        refilled = {i: float(price) for i, price in prices}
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
            "refilled_sar": refilled.get((e.payload or {}).get("new_appointment_id"))
            if e.type == "waitlist_slot_filled"
            else None,
            "created_at": to_local(e.created_at).isoformat(timespec="seconds"),
        }
        for e, patient, service, doctor, starts_at in rows
    ]


async def events_after(
    session: AsyncSession, after_id: int = 0, limit: int = FEED_LIMIT, agent: str | None = None
) -> list[dict]:
    """Events newer than `after_id`, oldest first. With after_id=0: the latest `limit`."""
    q = _events_query().limit(limit)
    if agent:
        q = q.where(Event.agent == agent, Event.type.not_in(HIDDEN_EVENTS))
    if after_id:
        return await _event_rows(session, q.where(Event.id > after_id).order_by(Event.id))
    return (await _event_rows(session, q.order_by(Event.id.desc())))[::-1]


def _chain_key(type_: str, appointment_id: int | None, payload: dict | None) -> int | None:
    """The appointment whose story an event belongs to.

    A reschedule is recorded on the new appointment, but what follows (the waitlist agent
    refilling the freed slot) happens to the old one.
    """
    if type_ == "appointment_rescheduled":
        return ((payload or {}).get("old") or {}).get("appointment_id") or appointment_id
    return appointment_id


async def chains(session: AsyncSession, limit: int = CHAIN_LIMIT) -> list[dict]:
    """What the agents did for one appointment, step by step. Most recently active first.

    Only appointments with at least two steps, plus the very latest one whatever its length.
    """
    recent = (
        await session.execute(
            select(Event.type, Event.appointment_id, Event.payload)
            .where(Event.appointment_id.is_not(None), Event.type.not_in(HIDDEN_EVENTS))
            .order_by(Event.id.desc())
            .limit(CHAIN_LOOKBACK)
        )
    ).all()
    keys = list(dict.fromkeys(_chain_key(*row) for row in recent))
    if not keys:
        return []
    old_id = Event.payload["old"]["appointment_id"].as_integer()
    rows = await _event_rows(
        session,
        _events_query()
        .where(
            Event.type.not_in(HIDDEN_EVENTS),
            or_(
                Event.appointment_id.in_(keys),
                and_(Event.type == "appointment_rescheduled", old_id.in_(keys)),
            ),
        )
        .order_by(Event.id),
    )
    steps: dict[int, list[dict]] = {k: [] for k in keys}
    for row in rows:
        key = _chain_key(row["type"], row["appointment_id"], row["payload"])
        if key in steps:
            steps[key].append(row)
    shown = [k for i, k in enumerate(keys) if i == 0 or len(steps[k]) > 1][:limit]
    return [{"appointment_id": k, "events": steps[k]} for k in shown]


async def agents(session: AsyncSession, now: datetime | None = None) -> dict:
    """Per agent: how much it did today, what it is keeping an eye on, and its last action."""
    now = now or now_utc()
    day = today_local(now)
    start, end = local_day_bounds(day)

    counts = {
        (agent, type_): n
        for agent, type_, n in await session.execute(
            select(Event.agent, Event.type, func.count())
            .where(Event.created_at >= start, Event.created_at < end)
            .group_by(Event.agent, Event.type)
        )
    }

    async def count(model, *where) -> int:
        return await session.scalar(select(func.count()).select_from(model).where(*where)) or 0

    rating = await session.scalar(
        select(func.avg(Review.rating)).where(Review.created_at >= now - timedelta(days=RECOVERED_WINDOW_DAYS))
    )
    expires_after = now - OFFER_TIMEOUT
    numbers = {
        "reception": {
            "messages": await count(
                Conversation, Conversation.role == "user",
                Conversation.created_at >= start, Conversation.created_at < end,
            ),
            "booked": counts.get(("reception", "appointment_booked"), 0),
        },
        "reminder": {
            "sent": counts.get(("reminder", "reminder_sent"), 0),
            "unconfirmed": await count(
                Appointment, Appointment.status == "booked",
                Appointment.starts_at > now, Appointment.starts_at <= now + timedelta(hours=24),
            ),
        },
        "waitlist": {
            "filled": counts.get(("waitlist", "waitlist_slot_filled"), 0),
            "waiting": await count(Waitlist, Waitlist.status.in_(("waiting", "offered"))),
            "offered": await count(Waitlist, Waitlist.status == "offered", Waitlist.offered_at > expires_after),
        },
        "payment": {
            "paid": counts.get(("payment", "invoice_paid"), 0),
            "pending": await count(Invoice, Invoice.status == "pending"),
        },
        "reviews": {
            "received": counts.get(("reviews", "review_received"), 0),
            "rating": round(float(rating), 1) if rating is not None else None,
        },
        "recall": {
            "sent": counts.get(("recall", "recall_sent"), 0),
            "due": await count(Patient, Patient.next_recall_date <= day),
        },
        "plan_followup": {
            "sent": counts.get(("plan_followup", "plan_followup_sent"), 0),
            "plans": await count(TreatmentPlan, TreatmentPlan.status == "active"),
        },
    }
    last_ids = (
        await session.scalars(
            select(func.max(Event.id))
            .where(Event.agent.in_(AGENTS), Event.type.not_in(HIDDEN_EVENTS))
            .group_by(Event.agent)
        )
    ).all()
    last = {e["agent"]: e for e in await _event_rows(session, _events_query().where(Event.id.in_(last_ids)))}
    return {key: {"numbers": numbers[key], "last": last.get(key)} for key in AGENTS}


def _chat_message(m: Conversation, patient: str) -> dict:
    return {
        "id": m.id,
        "patient_id": m.patient_id,
        "patient": patient,
        "role": m.role,
        "text": m.content,
        "created_at": to_local(m.created_at).isoformat(timespec="seconds"),
    }


def _chat_query() -> Select:
    return (
        select(Conversation, Patient.name)
        .join(Patient, Patient.id == Conversation.patient_id)
        .where(Conversation.role.in_(("user", "assistant")))
    )


async def chats(session: AsyncSession) -> list[dict]:
    """The latest messages of the most recently active chats, as one list, oldest first."""
    active = (
        select(Conversation.patient_id)
        .where(Conversation.patient_id.is_not(None), Conversation.role.in_(("user", "assistant")))
        .group_by(Conversation.patient_id)
        .order_by(func.max(Conversation.id).desc())
        .limit(CHAT_LIMIT)
    )
    ranked = (
        select(
            Conversation.id,
            func.row_number()
            .over(partition_by=Conversation.patient_id, order_by=Conversation.id.desc())
            .label("n"),
        )
        .where(Conversation.patient_id.in_(active), Conversation.role.in_(("user", "assistant")))
        .subquery()
    )
    rows = await session.execute(
        _chat_query()
        .where(Conversation.id.in_(select(ranked.c.id).where(ranked.c.n <= CHAT_MESSAGES)))
        .order_by(Conversation.id)
    )
    return [_chat_message(m, name) for m, name in rows]


async def chat_after(session: AsyncSession, after_id: int, limit: int = 100) -> list[dict]:
    rows = await session.execute(
        _chat_query().where(Conversation.id > after_id).order_by(Conversation.id).limit(limit)
    )
    return [_chat_message(m, name) for m, name in rows]


async def latest_chat_id(session: AsyncSession) -> int:
    return (await session.scalar(select(func.max(Conversation.id)))) or 0


async def latest_event_id(session: AsyncSession) -> int:
    return (await session.scalar(select(func.max(Event.id)))) or 0
