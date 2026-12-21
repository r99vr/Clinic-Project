"""Reminder agent: messages patients 24h and 2h before their appointment,
with inline buttons to confirm or cancel.

Runs as an APScheduler job (app/scheduler.py). Each appointment is handled in its
own transaction with a row lock, so a slow Telegram call or a second process
can't send the same reminder twice.

Events written (agent="reminder"):
- reminder_sent      payload: kind ("24h"/"2h"), starts_at, by_model, message_id
- reminder_failed    payload: kind, error (patient blocked the bot, chat gone...)
- appointment_confirmed  (from the button)
- appointment_cancelled  (from the button, via booking.cancel_appointment;
                          payload.source = "reminder_button")
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from pydantic_ai.models import Model
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.reminder.messages import ReminderFacts, compose, format_when
from app.db.models import Appointment, Doctor, Event, Patient, Service
from app.services import booking
from app.services.booking import BookingError, as_utc_db

log = logging.getLogger(__name__)

AGENT = "reminder"

# [GUESS] Reminder windows. The 24h reminder goes out once the appointment is
# within 24h (and more than 2h away); the 2h one once it is within 2h.
WINDOW_24H = timedelta(hours=24)
WINDOW_2H = timedelta(hours=2)
# [GUESS] Don't remind someone who just booked: wait this long after booking.
MIN_AGE_24H = timedelta(hours=1)
MIN_AGE_2H = timedelta(minutes=30)
# Max reminders per run, so one run can't spam if something goes wrong.
BATCH_LIMIT = 50


class ReminderCB(CallbackData, prefix="rm"):
    # confirm / ask (show "are you sure?") / cancel / keep
    action: str
    appointment_id: int


def reminder_keyboard(appointment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ مأكد", callback_data=ReminderCB(action="confirm", appointment_id=appointment_id).pack()
                ),
                InlineKeyboardButton(
                    text="❌ ألغِ الموعد", callback_data=ReminderCB(action="ask", appointment_id=appointment_id).pack()
                ),
            ]
        ]
    )


def cancel_confirm_keyboard(appointment_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="إيه، ألغِه", callback_data=ReminderCB(action="cancel", appointment_id=appointment_id).pack()
                ),
                InlineKeyboardButton(
                    text="لا، خلّه", callback_data=ReminderCB(action="keep", appointment_id=appointment_id).pack()
                ),
            ]
        ]
    )


def _emit(session: AsyncSession, type_: str, appt: Appointment, payload: dict) -> None:
    session.add(
        Event(type=type_, agent=AGENT, patient_id=appt.patient_id, appointment_id=appt.id, payload=payload)
    )


# ---------------------------------------------------------------- sending


def _due_kind(appt: Appointment, now: datetime) -> str | None:
    starts = as_utc_db(appt.starts_at)
    created = as_utc_db(appt.created_at)
    if starts <= now:
        return None
    if appt.reminder_2h_sent_at is None and starts <= now + WINDOW_2H:
        return "2h" if created <= now - MIN_AGE_2H else None
    if (
        appt.reminder_24h_sent_at is None
        and appt.status == "booked"
        and now + WINDOW_2H < starts <= now + WINDOW_24H
    ):
        return "24h" if created <= now - MIN_AGE_24H else None
    return None


async def _due_ids(session: AsyncSession, now: datetime) -> list[int]:
    rows = await session.scalars(
        select(Appointment.id)
        .join(Patient, Patient.id == Appointment.patient_id)
        .where(
            Appointment.status.in_(booking.ACTIVE_STATUSES),
            Appointment.starts_at > now,
            Appointment.starts_at <= now + WINDOW_24H,
            Patient.telegram_chat_id.is_not(None),
            (Appointment.reminder_2h_sent_at.is_(None))
            | ((Appointment.reminder_24h_sent_at.is_(None)) & (Appointment.status == "booked")),
        )
        .order_by(Appointment.starts_at)
        .limit(BATCH_LIMIT)
    )
    return list(rows.all())


@dataclass
class RunResult:
    sent: int = 0
    failed: int = 0
    skipped: int = 0


async def _send_one(
    session: AsyncSession, bot: Bot, appointment_id: int, now: datetime, model: Model | str | None
) -> str:
    appt = await session.scalar(
        select(Appointment)
        .where(Appointment.id == appointment_id)
        .with_for_update(skip_locked=True)
    )
    if appt is None or appt.status not in booking.ACTIVE_STATUSES:
        return "skipped"
    kind = _due_kind(appt, now)
    if kind is None:
        return "skipped"
    patient = await session.get(Patient, appt.patient_id)
    service = await session.get(Service, appt.service_id)
    doctor = await session.get(Doctor, appt.doctor_id)
    if patient is None or patient.telegram_chat_id is None or service is None or doctor is None:
        return "skipped"

    ask_confirm = appt.status == "booked"
    facts = ReminderFacts(
        kind=kind,
        patient_name=patient.name,
        service_name=service.name,
        doctor_name=doctor.name,
        when=format_when(appt.starts_at, now),
        ask_confirm=ask_confirm,
    )
    text, by_model = await compose(facts, model=model)
    base = {"kind": kind, "starts_at": booking.to_local(appt.starts_at).isoformat(timespec="minutes")}
    try:
        msg = await bot.send_message(
            patient.telegram_chat_id,
            text,
            reply_markup=reminder_keyboard(appt.id) if ask_confirm else None,
        )
    except (TelegramForbiddenError, TelegramBadRequest) as exc:
        # The patient blocked the bot or the chat is gone: retrying won't help.
        outcome, payload = "failed", {**base, "error": type(exc).__name__, "detail": str(exc)[:300]}
    else:
        outcome, payload = "sent", {**base, "by_model": by_model, "message_id": msg.message_id}
    # Mark both as done when the 2h one goes out, so the 24h one never follows it.
    if kind == "2h":
        appt.reminder_2h_sent_at = now
        appt.reminder_24h_sent_at = appt.reminder_24h_sent_at or now
    else:
        appt.reminder_24h_sent_at = now
    _emit(session, "reminder_sent" if outcome == "sent" else "reminder_failed", appt, payload)
    return outcome


async def run_reminders(
    *,
    bot: Bot,
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime | None = None,
    model: Model | str | None = None,
) -> RunResult:
    """One sweep. Safe to call any time (the dashboard's "simulate day" button can too)."""
    now = now or booking.now_utc()
    result = RunResult()
    async with session_factory() as s:
        ids = await _due_ids(s, now)
    for appointment_id in ids:
        async with session_factory() as s:
            try:
                outcome = await _send_one(s, bot, appointment_id, now, model)
                await s.commit()
            except Exception:
                # Network trouble etc.: nothing is marked, the next run retries.
                await s.rollback()
                log.exception("Reminder for appointment %s failed", appointment_id)
                outcome = "skipped"
        setattr(result, outcome, getattr(result, outcome) + 1)
    if ids:
        log.info("Reminders: %s", result)
    return result


# ---------------------------------------------------------------- buttons


@dataclass(frozen=True)
class ButtonOutcome:
    ok: bool
    notice: str  # short popup text for the button press
    footer: str | None = None  # line appended to the reminder message, keyboard removed


async def _own_appointment(session: AsyncSession, telegram_chat_id: int, appointment_id: int) -> tuple[Patient | None, Appointment | None]:
    patient = await session.scalar(select(Patient).where(Patient.telegram_chat_id == telegram_chat_id))
    if patient is None:
        return None, None
    appt = await session.scalar(
        select(Appointment).where(Appointment.id == appointment_id).with_for_update()
    )
    if appt is None or appt.patient_id != patient.id:
        return patient, None
    return patient, appt


def _not_active(appt: Appointment, now: datetime) -> ButtonOutcome | None:
    if appt.status == "cancelled":
        return ButtonOutcome(False, "هالموعد ملغي من قبل", "❌ الموعد ملغي")
    if appt.status in ("completed", "no_show") or as_utc_db(appt.starts_at) <= now:
        return ButtonOutcome(False, "وقت هالموعد فات", "⌛ وقت الموعد فات")
    return None


async def confirm_from_button(
    session: AsyncSession, *, telegram_chat_id: int, appointment_id: int, now: datetime | None = None
) -> ButtonOutcome:
    now = now or booking.now_utc()
    _, appt = await _own_appointment(session, telegram_chat_id, appointment_id)
    if appt is None:
        return ButtonOutcome(False, "ما لقيت هالموعد")
    if (bad := _not_active(appt, now)) is not None:
        return bad
    if appt.status == "confirmed":
        return ButtonOutcome(True, "موعدك مأكد من قبل 👍", "✅ تم تأكيد حضورك، ننتظرك")
    appt.status = "confirmed"
    _emit(session, "appointment_confirmed", appt, {
        "source": "reminder_button",
        "starts_at": booking.to_local(appt.starts_at).isoformat(timespec="minutes"),
    })
    await session.flush()
    return ButtonOutcome(True, "تم التأكيد ✅", "✅ تم تأكيد حضورك، ننتظرك")


async def cancel_from_button(
    session: AsyncSession, *, telegram_chat_id: int, appointment_id: int, now: datetime | None = None
) -> ButtonOutcome:
    now = now or booking.now_utc()
    patient, appt = await _own_appointment(session, telegram_chat_id, appointment_id)
    if patient is None or appt is None:
        return ButtonOutcome(False, "ما لقيت هالموعد")
    if (bad := _not_active(appt, now)) is not None:
        return bad
    try:
        await booking.cancel_appointment(
            session,
            patient_id=patient.id,
            appointment_id=appt.id,
            reason="ألغى من زر التذكير",
            now=now,
            agent=AGENT,
            source="reminder_button",
        )
    except BookingError:
        return ButtonOutcome(False, "ما قدرت ألغي الموعد، كلّم العيادة 🙏")
    return ButtonOutcome(
        True, "تم الإلغاء", "❌ تم إلغاء الموعد. إذا تبي موعد ثاني اكتب لي هنا وأحجز لك 🙏"
    )


async def check_active(
    session: AsyncSession, *, telegram_chat_id: int, appointment_id: int, now: datetime | None = None
) -> ButtonOutcome | None:
    """None if the appointment can still be cancelled/kept; else why not."""
    now = now or booking.now_utc()
    _, appt = await _own_appointment(session, telegram_chat_id, appointment_id)
    if appt is None:
        return ButtonOutcome(False, "ما لقيت هالموعد")
    return _not_active(appt, now)
