"""Waitlist agent: offer a freed slot to people on the waiting list.

Rule from the plan: offer the slot to the first 3 matching people at once; the
first to accept gets it and the others are told it was taken. If nobody
answers within 15 minutes, offer it to the next 3.

State lives in the existing tables, no new columns:
- `waitlist.status = 'offered'` + `offered_appointment_id` = the cancelled
  appointment whose slot is on offer (the current round).
- `events` rows (agent='waitlist', appointment_id = that cancelled appointment)
  record every round, so we know who was already asked and whether the slot
  is closed (filled or given up).

A declined or expired offer puts the person back to 'waiting' with the same
place in the list; they are just not asked again for this slot.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common import WorkerCtx, emit
from app.agents.formatting import ar_datetime
from app.agents.waitlist import llm
from app.bot.sender import Button
from app.db.models import Appointment, Doctor, Event, Patient, Service, Waitlist
from app.services import booking
from app.services.booking import BookingError, as_utc_db, to_local

log = logging.getLogger(__name__)

AGENT = "waitlist"
TRIGGER_EVENTS = ("appointment_cancelled", "appointment_rescheduled")

# From the plan.
OFFER_BATCH = 3
OFFER_TIMEOUT = timedelta(minutes=15)

CLOSED_EVENTS = ("waitlist_slot_filled", "waitlist_slot_unfilled")

TAKEN_TEXT = "للأسف الموعد انحجز لشخص ثاني 🙏 اسمك باقي في قائمة الانتظار، وبنبلغك أول ما يفضى موعد ثاني."
EXPIRED_TEXT = "انتهى وقت هذا العرض ⏱️ اسمك باقي في قائمة الانتظار، وبنبلغك بالموعد الجاي."
DECLINED_TEXT = "تمام، ما حجزناه لك 👍 اسمك باقي في قائمة الانتظار."
GONE_TEXT = "هذا العرض ما عاد متاح 🙏 اسمك باقي في قائمة الانتظار."


def accept_data(waitlist_id: int) -> str:
    return f"wl:a:{waitlist_id}"


def decline_data(waitlist_id: int) -> str:
    return f"wl:d:{waitlist_id}"


@dataclass(frozen=True)
class FreedSlot:
    appointment_id: int  # the cancelled appointment
    patient_id: int  # who gave it up (never offered their own slot back)
    doctor_id: int
    starts_at: datetime  # UTC
    ends_at: datetime  # UTC

    @property
    def minutes(self) -> int:
        return int((self.ends_at - self.starts_at).total_seconds() // 60)


# ---------------------------------------------------------------- reading state


def freed_appointment_id(event: Event) -> int | None:
    if event.type == "appointment_cancelled":
        return event.appointment_id or (event.payload or {}).get("appointment_id")
    if event.type == "appointment_rescheduled":
        return ((event.payload or {}).get("old") or {}).get("appointment_id")
    return None


async def _load_slot(session: AsyncSession, appointment_id: int, *, lock: bool = False) -> FreedSlot | None:
    query = select(Appointment).where(Appointment.id == appointment_id)
    if lock:
        query = query.with_for_update()
    appt = await session.scalar(query)
    if appt is None or appt.status != "cancelled":
        return None
    return FreedSlot(appt.id, appt.patient_id, appt.doctor_id, as_utc_db(appt.starts_at), as_utc_db(appt.ends_at))


async def _slot_events(session: AsyncSession, appointment_id: int) -> list[Event]:
    return list(
        (
            await session.scalars(
                select(Event)
                .where(Event.agent == AGENT, Event.appointment_id == appointment_id)
                .order_by(Event.id)
            )
        ).all()
    )


def _is_closed(events: list[Event]) -> bool:
    return any(e.type in CLOSED_EVENTS for e in events)


def _asked_ids(events: list[Event]) -> set[int]:
    return {wid for e in events if e.type == "waitlist_offer_sent" for wid in e.payload.get("waitlist_ids", [])}


def _offer_messages(events: list[Event]) -> dict[int, tuple[int, int]]:
    """waitlist_id -> (chat_id, message_id) of the offer message."""
    out: dict[int, tuple[int, int]] = {}
    for e in events:
        if e.type == "waitlist_offer_sent":
            for o in e.payload.get("offers", []):
                if o.get("message_id"):
                    out[o["waitlist_id"]] = (o["chat_id"], o["message_id"])
    return out


def _fits(entry: Waitlist, service: Service, slot: FreedSlot) -> bool:
    if service.duration_minutes > slot.minutes:
        return False
    allowed = service.doctor_ids or None
    if allowed is not None and slot.doctor_id not in allowed:
        return False
    if entry.doctor_id is not None and entry.doctor_id != slot.doctor_id:
        return False
    local = to_local(slot.starts_at)
    if entry.preferred_days and local.weekday() not in entry.preferred_days:
        return False
    if entry.preferred_period:
        start_h, end_h = booking.PARTS_OF_DAY[entry.preferred_period]
        if not start_h <= local.hour < end_h:
            return False
    return True


async def _slot_still_free(session: AsyncSession, slot: FreedSlot, now: datetime) -> str | None:
    """None if the slot can still be offered, else the reason it can't."""
    if slot.starts_at < now + booking.MIN_LEAD:
        return "too_soon"
    busy = await booking._busy_intervals(session, [slot.doctor_id], slot.starts_at, slot.ends_at)
    if busy[slot.doctor_id]:
        return "rebooked"
    return None


# ---------------------------------------------------------------- offering


async def handle_freed_slot(ctx: WorkerCtx, event: Event) -> None:
    """Event handler for appointment_cancelled / appointment_rescheduled."""
    appointment_id = freed_appointment_id(event)
    if appointment_id is None:
        return
    async with ctx.session_factory() as s:
        if await _slot_events(s, appointment_id):  # already handled (restart, duplicate event)
            return
    await offer_next_round(ctx, appointment_id)


async def offer_next_round(ctx: WorkerCtx, appointment_id: int) -> int:
    """Offer the slot to the next matching people. Returns how many were asked."""
    now = ctx.now()
    async with ctx.session_factory() as s:
        slot = await _load_slot(s, appointment_id, lock=True)  # serialises rounds for this slot
        if slot is None:
            return 0
        events = await _slot_events(s, appointment_id)
        if _is_closed(events):
            return 0
        still_offered = await s.scalar(
            select(Waitlist.id).where(Waitlist.status == "offered", Waitlist.offered_appointment_id == appointment_id)
        )
        if still_offered is not None:  # a round is still open
            return 0
        reason = await _slot_still_free(s, slot, now)
        if reason is None:
            picked = await _pick_candidates(s, slot, exclude=_asked_ids(events))
            if not picked:
                reason = "no_one_left" if events else "no_match"
        else:
            picked = []
        if reason is not None:
            emit(s, "waitlist_slot_unfilled", agent=AGENT, appointment_id=appointment_id,
                 payload={"reason": reason, "rounds": sum(e.type == "waitlist_offer_sent" for e in events)})
            await s.commit()
            return 0

        doctor = await s.get(Doctor, slot.doctor_id)
        for entry, _service, _patient in picked:
            entry.status = "offered"
            entry.offered_appointment_id = appointment_id
            entry.offered_at = now
        round_no = 1 + sum(e.type == "waitlist_offer_sent" for e in events)
        offer_event = emit(
            s, "waitlist_offer_sent", agent=AGENT, appointment_id=appointment_id,
            payload={
                "round": round_no,
                "waitlist_ids": [e.id for e, _, _ in picked],
                "patient_ids": [p.id for _, _, p in picked],
                "starts_at": to_local(slot.starts_at).isoformat(timespec="minutes"),
                "doctor_id": slot.doctor_id,
                "doctor_name": doctor.name if doctor else None,
                "expires_at": (now + OFFER_TIMEOUT).isoformat(timespec="seconds"),
                "offers": [],
            },
        )
        await s.commit()
        offers = [(e.id, sv.name, p.name, p.telegram_chat_id) for e, sv, p in picked]
        when = ar_datetime(to_local(slot.starts_at))
        doctor_name = doctor.name if doctor else ""
        event_id = offer_event.id

    # Messages go out after the commit, all at once (the model writes the opening line).
    async def send_one(waitlist_id: int, service_name: str, name: str, chat_id: int) -> dict:
        opener = await llm.offer_opener(ctx, patient_name=name, service_name=service_name)
        text = (
            f"{opener}\n\n"
            f"🦷 {service_name}\n📅 {when}\n👩‍⚕️ {doctor_name}\n\n"
            f"عرضناه على كم شخص من قائمة الانتظار، وأول واحد يضغط «أبيه» ياخذه. "
            f"العرض ينتهي بعد {llm.ar_digits(int(OFFER_TIMEOUT.total_seconds() // 60))} دقيقة."
        )
        message_id = await ctx.messenger.send(
            chat_id, text,
            [[Button("أبيه ✅", accept_data(waitlist_id)), Button("ما يناسبني", decline_data(waitlist_id))]],
        )
        return {"waitlist_id": waitlist_id, "chat_id": chat_id, "message_id": message_id}

    sent = await asyncio.gather(*(send_one(*o) for o in offers))
    async with ctx.session_factory() as s:
        ev = await s.get(Event, event_id)
        ev.payload = {**ev.payload, "offers": list(sent)}
        await s.commit()
    return len(offers)


async def _pick_candidates(
    session: AsyncSession, slot: FreedSlot, *, exclude: set[int]
) -> list[tuple[Waitlist, Service, Patient]]:
    rows = await session.execute(
        select(Waitlist, Service, Patient)
        .join(Service, Service.id == Waitlist.service_id)
        .join(Patient, Patient.id == Waitlist.patient_id)
        .where(
            Waitlist.status == "waiting",
            Patient.telegram_chat_id.is_not(None),
            Patient.id != slot.patient_id,
        )
        .order_by(Waitlist.position, Waitlist.id)
        .with_for_update(of=Waitlist, skip_locked=True)
    )
    picked: list[tuple[Waitlist, Service, Patient]] = []
    seen_patients: set[int] = set()
    for entry, service, patient in rows.all():
        if entry.id in exclude or patient.id in seen_patients or not _fits(entry, service, slot):
            continue
        # One offer per patient: skip if they're on another open offer right now.
        busy = await session.scalar(
            select(Waitlist.id).where(Waitlist.patient_id == patient.id, Waitlist.status == "offered")
        )
        if busy is not None:
            continue
        picked.append((entry, service, patient))
        seen_patients.add(patient.id)
        if len(picked) == OFFER_BATCH:
            break
    return picked


# ---------------------------------------------------------------- answers


async def _own_entry(session: AsyncSession, waitlist_id: int, chat_id: int) -> Waitlist | None:
    """Load and lock the patient's own entry.

    Lock order is always slot (cancelled appointment) first, then waitlist rows,
    so two patients tapping «أبيه» at once can't deadlock.
    """
    slot_id = await session.scalar(select(Waitlist.offered_appointment_id).where(Waitlist.id == waitlist_id))
    if slot_id is not None:
        await session.execute(select(Appointment.id).where(Appointment.id == slot_id).with_for_update())
    entry = await session.scalar(select(Waitlist).where(Waitlist.id == waitlist_id).with_for_update())
    if entry is None:
        return None
    patient = await session.get(Patient, entry.patient_id)
    if patient is None or patient.telegram_chat_id != chat_id:
        return None
    return entry


async def _why_gone(session: AsyncSession, waitlist_id: int) -> str:
    """A button on an offer that is no longer open: taken by someone else, or expired."""
    last_offer = await session.scalar(
        select(Event)
        .where(
            Event.agent == AGENT,
            Event.type == "waitlist_offer_sent",
            Event.payload["waitlist_ids"].contains([waitlist_id]),
        )
        .order_by(Event.id.desc())
        .limit(1)
    )
    if last_offer is not None:
        filled = await session.scalar(
            select(Event.id).where(
                Event.agent == AGENT,
                Event.type == "waitlist_slot_filled",
                Event.appointment_id == last_offer.appointment_id,
            )
        )
        if filled is not None:
            return TAKEN_TEXT
    return GONE_TEXT


def _back_to_waiting(entry: Waitlist) -> None:
    entry.status = "waiting"
    entry.offered_appointment_id = None
    entry.offered_at = None


async def accept(ctx: WorkerCtx, *, waitlist_id: int, chat_id: int) -> str:
    """The patient pressed «أبيه». Returns the text to show them."""
    now = ctx.now()
    async with ctx.session_factory() as s:
        entry = await _own_entry(s, waitlist_id, chat_id)
        if entry is None:
            return GONE_TEXT
        if entry.status == "booked":
            return "الموعد محجوز لك من قبل ✅"
        if entry.status != "offered" or entry.offered_appointment_id is None:
            return await _why_gone(s, entry.id)
        appointment_id = entry.offered_appointment_id
        slot = await _load_slot(s, appointment_id, lock=True)  # one accept at a time per slot
        events = await _slot_events(s, appointment_id)
        if slot is None or _is_closed(events):
            _back_to_waiting(entry)
            await s.commit()
            return TAKEN_TEXT
        try:
            new = await booking.book_appointment(
                s, patient_id=entry.patient_id, service_id=entry.service_id, doctor_id=slot.doctor_id,
                starts_at=slot.starts_at, source="waitlist", now=now,
            )
        except BookingError as exc:
            await s.rollback()
            return await _slot_lost(ctx, appointment_id, waitlist_id, exc.code)

        entry.status = "booked"
        others = list(
            (
                await s.scalars(
                    select(Waitlist).where(
                        Waitlist.status == "offered",
                        Waitlist.offered_appointment_id == appointment_id,
                        Waitlist.id != entry.id,
                    )
                )
            ).all()
        )
        for other in others:
            _back_to_waiting(other)
        service = await s.get(Service, entry.service_id)
        doctor = await s.get(Doctor, slot.doctor_id)
        emit(
            s, "waitlist_slot_filled", agent=AGENT, patient_id=entry.patient_id, appointment_id=appointment_id,
            payload={
                "waitlist_id": entry.id,
                "new_appointment_id": new.id,
                "starts_at": to_local(new.starts_at).isoformat(timespec="minutes"),
                "service_name": service.name if service else None,
                "doctor_name": doctor.name if doctor else None,
                "minutes_to_fill": _minutes_since_first_offer(events, now),
            },
        )
        await s.commit()
        messages = _offer_messages(events)
        when = ar_datetime(to_local(new.starts_at))
        reply = f"تم ✅ حجزنا لك {service.name if service else 'الموعد'} يوم {when} مع {doctor.name if doctor else 'الطبيب'}. نشوفك على خير!"

    await asyncio.gather(*(ctx.messenger.edit(*messages[o.id], TAKEN_TEXT) for o in others if o.id in messages))
    return reply


def _minutes_since_first_offer(events: list[Event], now: datetime) -> int | None:
    for e in events:
        if e.type == "waitlist_offer_sent" and e.created_at is not None:
            return max(0, int((now - as_utc_db(e.created_at)).total_seconds() // 60))
    return None


async def _slot_lost(ctx: WorkerCtx, appointment_id: int, waitlist_id: int, code: str) -> str:
    """Booking failed (e.g. reception rebooked the time). Close the slot for everyone."""
    async with ctx.session_factory() as s:
        offered = list(
            (
                await s.scalars(
                    select(Waitlist)
                    .where(Waitlist.status == "offered", Waitlist.offered_appointment_id == appointment_id)
                    .with_for_update()
                )
            ).all()
        )
        for entry in offered:
            _back_to_waiting(entry)
        events = await _slot_events(s, appointment_id)
        if not _is_closed(events):
            emit(s, "waitlist_slot_unfilled", agent=AGENT, appointment_id=appointment_id,
                 payload={"reason": code})
        await s.commit()
        messages = _offer_messages(events)
    await asyncio.gather(
        *(ctx.messenger.edit(*messages[e.id], TAKEN_TEXT) for e in offered if e.id in messages and e.id != waitlist_id)
    )
    return TAKEN_TEXT


async def decline(ctx: WorkerCtx, *, waitlist_id: int, chat_id: int) -> str:
    async with ctx.session_factory() as s:
        entry = await _own_entry(s, waitlist_id, chat_id)
        if entry is None:
            return GONE_TEXT
        if entry.status != "offered" or entry.offered_appointment_id is None:
            return await _why_gone(s, entry.id)
        appointment_id = entry.offered_appointment_id
        _back_to_waiting(entry)
        emit(s, "waitlist_offer_declined", agent=AGENT, patient_id=entry.patient_id, appointment_id=appointment_id,
             payload={"waitlist_id": entry.id})
        await s.commit()
    # If everyone in this round said no, move on now instead of waiting 15 minutes.
    await offer_next_round(ctx, appointment_id)
    return DECLINED_TEXT


async def open_offer_for_chat(ctx: WorkerCtx, chat_id: int) -> int | None:
    """The waitlist id of this chat's open offer, if any (for typed answers)."""
    async with ctx.session_factory() as s:
        return await s.scalar(
            select(Waitlist.id)
            .join(Patient, Patient.id == Waitlist.patient_id)
            .where(Patient.telegram_chat_id == chat_id, Waitlist.status == "offered")
            .order_by(Waitlist.offered_at.desc())
            .limit(1)
        )


# ---------------------------------------------------------------- timeout sweep


async def expire_offers(ctx: WorkerCtx) -> int:
    """Run every minute or so: close offers nobody answered within 15 minutes."""
    now = ctx.now()
    async with ctx.session_factory() as s:
        stale = list(
            (
                await s.scalars(
                    select(Waitlist)
                    .where(Waitlist.status == "offered", Waitlist.offered_at < now - OFFER_TIMEOUT)
                    .with_for_update(skip_locked=True)
                )
            ).all()
        )
        if not stale:
            return 0
        by_slot: dict[int, list[Waitlist]] = {}
        for entry in stale:
            by_slot.setdefault(entry.offered_appointment_id, []).append(entry)
        edits: list[tuple[int, int]] = []
        for appointment_id, entries in by_slot.items():
            messages = _offer_messages(await _slot_events(s, appointment_id))
            for entry in entries:
                _back_to_waiting(entry)
                if entry.id in messages:
                    edits.append(messages[entry.id])
            emit(s, "waitlist_offer_expired", agent=AGENT, appointment_id=appointment_id,
                 payload={"waitlist_ids": [e.id for e in entries]})
        await s.commit()
    await asyncio.gather(*(ctx.messenger.edit(c, m, EXPIRED_TEXT) for c, m in edits))
    for appointment_id in by_slot:
        await offer_next_round(ctx, appointment_id)
    return len(stale)
