"""Shared by the two agents that write to patients first: recall and plan_followup.

Both do the same thing for a different reason: message a patient about one service,
offer a few free times as buttons, and book on one tap. This module holds the rules
on how often to write, the message itself, and the buttons. Each agent decides who
is due and why (see recall/service.py and plan_followup/service.py).

Events (agent = the kind's name, also used as appointments.source):
- <agent>_sent, <agent>_failed   a message went out / Telegram refused it
- <agent>_needs_call             staff should phone: payload.reason = no_telegram / no_booking
- <agent>_snoozed                the patient pressed "not now"
- appointment_booked             booked from a button

`payload.cycle` names the reason for writing (one recall date, one plan step), so
limits start over when the reason changes.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic_ai import Agent, ModelMessagesTypeAdapter
from pydantic_ai.messages import ModelResponse, TextPart
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common import WorkerCtx, ask_model, emit
from app.agents.formatting import ar_datetime
from app.bot.sender import Button, Keyboard
from app.db.models import Appointment, Conversation, Doctor, Event, Patient, Service
from app.services import booking
from app.services.booking import BookingError, Slot, to_local

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Kind:
    agent: str  # events.agent and appointments.source
    prefix: str  # callback_data prefix
    gap: timedelta  # wait this long between two messages about the same thing
    max_messages: int  # then stop writing and ask staff to call
    snooze: timedelta  # wait this long after "not now"


# [GUESS] How often each agent may write.
RECALL = Kind("recall", "rc", gap=timedelta(days=14), max_messages=2, snooze=timedelta(days=30))
PLAN_FOLLOWUP = Kind("plan_followup", "pf", gap=timedelta(days=7), max_messages=3, snooze=timedelta(days=14))
KINDS = {k.prefix: k for k in (RECALL, PLAN_FOLLOWUP)}

# [GUESS] Never two of these messages (from either agent) within this many days.
QUIET = timedelta(days=3)
# [GUESS] Offer one time on each of the next few open days.
OFFERED_SLOTS = 3
OFFER_DAYS = 7
# [GUESS] A booking made in the chat this soon after a message counts as the agent's.
CREDIT_WINDOW = timedelta(days=7)
# At most this many patients per run.
BATCH_LIMIT = 50


@dataclass
class RunResult:
    sent: int = 0
    failed: int = 0
    needs_call: int = 0
    skipped: int = 0


@dataclass(frozen=True)
class Offer:
    """One message to one patient."""

    cycle: str
    service: Service
    opener: Callable[[], Awaitable[str]]  # called only if a message is really going out
    ref: int = 0  # treatment plan id, 0 for recall
    doctor_id: int | None = None  # preferred doctor
    payload: dict = field(default_factory=dict)


# ---------------------------------------------------------------- who may be messaged


def _record(
    session: AsyncSession, kind: Kind, what: str, *, patient_id: int, now: datetime, payload: dict
) -> None:
    # created_at is set here because the limits below compare it with the caller's clock.
    emit(session, f"{kind.agent}_{what}", agent=kind.agent, patient_id=patient_id, payload=payload).created_at = now


async def _decide(
    session: AsyncSession, kind: Kind, patient: Patient, cycle: str, now: datetime
) -> Literal["send", "no_telegram", "no_booking"] | None:
    rows = (
        await session.execute(
            select(Event.type, func.count(), func.max(Event.created_at))
            .where(Event.agent == kind.agent, Event.patient_id == patient.id, Event.payload["cycle"].astext == cycle)
            .group_by(Event.type)
        )
    ).all()
    count = {t: n for t, n, _ in rows}
    last = {t: at for t, _, at in rows}
    sent, failed, snoozed, called = (f"{kind.agent}_{w}" for w in ("sent", "failed", "snoozed", "needs_call"))

    if called in count:
        return None
    if patient.telegram_chat_id is None:
        return "no_telegram"
    if sent in last and last[sent] > now - kind.gap:
        return None
    if snoozed in last and last[snoozed] > now - kind.snooze:
        return None
    if count.get(sent, 0) + count.get(failed, 0) >= kind.max_messages:
        return "no_booking"
    recent = await session.scalar(
        select(Event.id)
        .where(
            Event.patient_id == patient.id,
            Event.type.in_([f"{k.agent}_sent" for k in KINDS.values()]),
            Event.created_at > now - QUIET,
        )
        .limit(1)
    )
    return None if recent is not None else "send"


async def upcoming_for(session: AsyncSession, patient_id: int, now: datetime, service_id: int | None = None) -> Appointment | None:
    query = select(Appointment).where(
        Appointment.patient_id == patient_id,
        Appointment.status.in_(booking.ACTIVE_STATUSES),
        Appointment.starts_at > now,
    )
    if service_id is not None:
        query = query.where(Appointment.service_id == service_id)
    return await session.scalar(query.order_by(Appointment.starts_at).limit(1))


async def lock_patient(session: AsyncSession, patient_id: int, *, skip_locked: bool = False) -> Patient | None:
    # FOR NO KEY UPDATE: the patient can still chat and book while a message is being written.
    return await session.scalar(
        select(Patient)
        .where(Patient.id == patient_id)
        .with_for_update(key_share=True, skip_locked=skip_locked)
        .execution_options(populate_existing=True)
    )


# ---------------------------------------------------------------- the message


async def _pick_slots(
    session: AsyncSession, *, service_id: int, doctor_id: int | None, patient_id: int, now: datetime
) -> list[Slot]:
    tomorrow = to_local(now).date() + timedelta(days=1)
    slots: list[Slot] = []
    for doctor in dict.fromkeys((doctor_id, None)):  # the preferred doctor first, then anyone
        slots = await booking.find_free_slots(
            session, service_id=service_id, doctor_id=doctor, now=now, limit=1000,
            date_from=tomorrow, date_to=tomorrow + timedelta(days=OFFER_DAYS - 1),
        )
        if slots:
            break
    by_day: dict[object, list[Slot]] = {}
    for slot in slots:
        by_day.setdefault(slot.starts_at.date(), []).append(slot)
    # Vary the hour by patient, so people messaged together aren't all offered the same time.
    return [day[patient_id % len(day)] for day in list(by_day.values())[:OFFERED_SLOTS]]


def _keyboard(kind: Kind, *, ref: int, service_id: int, slots: list[Slot]) -> Keyboard:
    rows = [
        [Button(f"🗓 {ar_datetime(s.starts_at)}",
                f"{kind.prefix}:b:{ref}:{service_id}:{s.doctor_id}:{int(s.starts_at.timestamp())}")]
        for s in slots
    ]
    rows.append([
        Button("وقت ثاني", f"{kind.prefix}:o:{ref}:{service_id}"),
        Button("مو الحين", f"{kind.prefix}:n:{ref}:{service_id}"),
    ])
    return rows


async def write_opener(
    agent: Agent[None, str], prompt: str, *, ctx: WorkerCtx, patient_name: str, fallback: str
) -> str:
    text = (await ask_model(agent, prompt, ctx=ctx, fallback=fallback) or "").strip()
    # The service and times are added by code, so the model must not invent numbers. It also
    # sometimes misspells the name ("براكان" for "راكان"), so look for it as a whole word.
    first_name = re.escape((patient_name.split() or [""])[0])
    if (
        not text
        or len(text) > 300
        or re.search(r"[0-9٠-٩{}]", text)
        or not re.search(rf"(?<!\w){first_name}(?!\w)", text)
    ):
        log.warning("%s: the model's text failed the checks; using the fallback", agent.name)
        return fallback
    return text


def _remember(session: AsyncSession, patient: Patient, text: str) -> None:
    """Put our message in the chat history, so the reception agent understands a typed reply to it."""
    message = ModelResponse(parts=[TextPart(text)])
    session.add(
        Conversation(
            patient_id=patient.id,
            telegram_chat_id=patient.telegram_chat_id,
            role="assistant",
            content=text,
            message_json=ModelMessagesTypeAdapter.dump_python([message], mode="json"),
        )
    )


async def deliver(ctx: WorkerCtx, session: AsyncSession, kind: Kind, patient: Patient, offer: Offer) -> str:
    """Message the patient if the limits allow it. Returns a RunResult field name. The caller commits."""
    now = ctx.now()
    decision = await _decide(session, kind, patient, offer.cycle, now)
    if decision is None:
        return "skipped"
    payload = {
        "cycle": offer.cycle, "service_id": offer.service.id, "service_name": offer.service.name, **offer.payload
    }
    if decision != "send":
        _record(session, kind, "needs_call", patient_id=patient.id, now=now, payload={**payload, "reason": decision})
        return "needs_call"

    slots = await _pick_slots(
        session, service_id=offer.service.id, doctor_id=offer.doctor_id, patient_id=patient.id, now=now
    )
    ask = "اختر وقت يناسبك من تحت 👇" if slots else "اكتب لي الوقت اللي يناسبك وأشوف لك موعد 👇"
    text = f"{await offer.opener()}\n\n🦷 {offer.service.name}\n{ask}"
    assert patient.telegram_chat_id is not None  # _decide checked it
    message_id = await ctx.messenger.send(
        patient.telegram_chat_id, text, _keyboard(kind, ref=offer.ref, service_id=offer.service.id, slots=slots)
    )
    if message_id is None:
        _record(session, kind, "failed", patient_id=patient.id, now=now, payload=payload)
        return "failed"
    _remember(session, patient, text)
    _record(session, kind, "sent", patient_id=patient.id, now=now, payload={**payload, "message_id": message_id})
    return "sent"


async def run_each(
    ctx: WorkerCtx, kind: Kind, ids: list[int], one: Callable[[AsyncSession, int], Awaitable[str]]
) -> RunResult:
    """Handle each id in its own transaction; one failure doesn't stop the rest."""
    result = RunResult()
    for id_ in ids:
        if result.sent + result.failed + result.needs_call >= BATCH_LIMIT:
            break
        async with ctx.session_factory() as s:
            try:
                outcome = await one(s, id_)
                await s.commit()
            except Exception:
                await s.rollback()
                log.exception("%s failed for id %s", kind.agent, id_)
                outcome = "skipped"
        setattr(result, outcome, getattr(result, outcome) + 1)
    log.info("%s: %s", kind.agent, result)
    return result


# ---------------------------------------------------------------- the buttons


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: Keyboard | None = None


GONE = Reply("هالعرض ما عاد متاح 🙏 اكتب لي وش تحتاج وأخدمك.")


async def press(ctx: WorkerCtx, *, data: str, chat_id: int) -> Reply:
    """Handle a button: "<prefix>:<b|o|n>:<ref>:<service_id>[:<doctor_id>:<unix time>]"."""
    # Imported here because the agent modules import this one.
    from app.agents.plan_followup.service import plan_cycle
    from app.agents.recall.service import recall_cycle

    try:
        prefix, action, *numbers = data.split(":")
        kind = KINDS[prefix]
        ref, service_id, *slot = (int(n) for n in numbers)
        doctor_id, starts_at = (slot[0], datetime.fromtimestamp(slot[1], timezone.utc)) if action == "b" else (0, None)
    except (KeyError, ValueError, IndexError, OverflowError, OSError):
        return GONE
    now = ctx.now()

    async with ctx.session_factory() as s:
        patient_id = await s.scalar(select(Patient.id).where(Patient.telegram_chat_id == chat_id))
        patient = await lock_patient(s, patient_id) if patient_id is not None else None
        service = await s.get(Service, service_id)
        if patient is None or service is None:
            return GONE

        existing = await upcoming_for(s, patient.id, now, service_id)
        if existing is not None:
            return Reply(f"موعدك محجوز من قبل ✅\n🦷 {service.name}\n🕓 {ar_datetime(to_local(existing.starts_at))}")

        if kind is PLAN_FOLLOWUP:
            cycle = await plan_cycle(s, plan_id=ref, patient_id=patient.id, service_id=service_id)
        else:
            cycle = recall_cycle(patient)
        if cycle is None:  # the step was done or the plan closed since we wrote
            return GONE

        if action == "o":
            text = f"تمام 👍 اكتب لي اليوم والوقت اللي يناسبك وأحجز لك {service.name}."
            _remember(s, patient, text)
            await s.commit()
            return Reply(text)
        if action == "n":
            _record(s, kind, "snoozed", patient_id=patient.id, now=now,
                    payload={"cycle": cycle, "service_id": service_id, "service_name": service.name})
            await s.commit()
            return Reply("تمام، نذكّرك بعدين 🙏 ومتى ما احتجت موعد اكتب لي هنا.")
        if starts_at is None:
            return GONE

        try:
            appt = await booking.book_appointment(
                s, patient_id=patient.id, service_id=service_id, doctor_id=doctor_id,
                starts_at=starts_at, source=kind.agent, agent=kind.agent, now=now,
            )
        except BookingError:  # taken, or an old message: offer fresh times
            slots = await _pick_slots(s, service_id=service_id, doctor_id=doctor_id, patient_id=patient.id, now=now)
            if not slots:
                return Reply(f"هالوقت راح 🙏 اكتب لي الوقت اللي يناسبك وأشوف لك موعد {service.name}.")
            return Reply(
                f"هالوقت راح 🙏 هذي أوقات ثانية لـ{service.name}:",
                _keyboard(kind, ref=ref, service_id=service_id, slots=slots),
            )
        doctor = await s.get(Doctor, appt.doctor_id)
        text = (
            f"✅ تم حجز موعدك\n🦷 {service.name} مع {doctor.name if doctor else ''}\n"
            f"🕓 {ar_datetime(to_local(appt.starts_at))}\nننتظرك!"
        )
        _remember(s, patient, text)
        await s.commit()
        return Reply(text)


# ---------------------------------------------------------------- credit for chat bookings


async def booking_source(session: AsyncSession, *, patient_id: int, service_id: int, now: datetime) -> str:
    """appointments.source for a booking made in the chat: the agent whose recent message
    about this service brought the patient back, else "telegram"."""
    event = await session.scalar(
        select(Event)
        .where(
            Event.patient_id == patient_id,
            Event.type.in_([f"{k.agent}_sent" for k in KINDS.values()]),
            Event.payload["service_id"].astext == str(service_id),
            Event.created_at > now - CREDIT_WINDOW,
        )
        .order_by(Event.created_at.desc())
        .limit(1)
    )
    if event is None:
        return "telegram"
    credited = await session.scalar(  # one message earns one booking
        select(Appointment.id)
        .where(
            Appointment.patient_id == patient_id,
            Appointment.service_id == service_id,
            Appointment.source == event.agent,
            Appointment.status != "cancelled",
            Appointment.created_at >= event.created_at,
        )
        .limit(1)
    )
    return "telegram" if credited is not None else event.agent
