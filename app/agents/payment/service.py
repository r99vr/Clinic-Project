"""Payment agent: invoice a finished visit, take a FAKE payment, remind once.

There is no payment gateway: the "pay" button in Telegram marks the invoice as
paid right away and no money moves. The messages say so.

Flow: `visit_completed` -> invoice + message with a pay button -> the patient
taps it, or staff record a payment at the clinic -> `invoice_paid`, which the reviews agent listens to. An invoice still
unpaid after REMIND_AFTER gets one reminder (invoices.reminder_sent_at), and the
dashboard counts invoices paid after that as recovered money.

Events (agent="payment", appointment_id always set, payload has invoice_id and amount_sar):
invoice_created, invoice_sent, invoice_send_failed (payload.reason), invoice_paid (payload.method: fake/clinic),
payment_reminder_sent, payment_reminder_failed.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common import WorkerCtx, emit
from app.agents.formatting import ar_datetime, ar_digits
from app.agents.payment import llm
from app.agents.reception.faq import CLINIC_NAME
from app.bot.sender import Button, Keyboard
from app.db.models import Appointment, Doctor, Event, Invoice, Patient, Service
from app.services.booking import BookingError, now_utc, to_local

log = logging.getLogger(__name__)

AGENT = "payment"
TRIGGER_EVENTS = ("visit_completed",)
# [GUESS] One reminder, a day after the invoice; very old invoices are left alone.
REMIND_AFTER = timedelta(hours=24)
REMIND_MAX_AGE = timedelta(days=14)
# How far back the sweep looks for finished visits the event loop missed.
CATCH_UP = timedelta(days=2)
BATCH_LIMIT = 100

FAKE_NOTE = "دفع تجريبي: ما ينخصم منك أي مبلغ."


def pay_data(invoice_id: int) -> str:
    return f"py:{invoice_id}"


def ar_amount(amount: Decimal) -> str:
    text = f"{amount:,.2f}".removesuffix(".00")
    return ar_digits(text.replace(",", "٬").replace(".", "٫"))


def _pay_keyboard(invoice: Invoice) -> Keyboard:
    return [[Button(f"💳 ادفع {ar_amount(invoice.amount_sar)} ريال", pay_data(invoice.id))]]


def _facts(invoice: Invoice) -> dict:
    return {"invoice_id": invoice.id, "amount_sar": float(invoice.amount_sar)}


# ---------------------------------------------------------------- invoice


async def handle_visit_completed(ctx: WorkerCtx, event: Event) -> None:
    if event.appointment_id:
        await invoice_visit(ctx, event.appointment_id)


async def invoice_visit(ctx: WorkerCtx, appointment_id: int) -> bool:
    """Create the visit's invoice and send it, once each. Returns True if sent now."""
    async with ctx.session_factory() as s:
        # Locking the appointment makes two runs for the same visit take turns.
        row = (
            await s.execute(
                select(Appointment, Patient, Service, Doctor)
                .join(Patient, Patient.id == Appointment.patient_id)
                .join(Service, Service.id == Appointment.service_id)
                .join(Doctor, Doctor.id == Appointment.doctor_id)
                .where(Appointment.id == appointment_id)
                .with_for_update(of=Appointment)
            )
        ).first()
        if row is None or row[0].status != "completed":
            return False
        appt, patient, service, doctor = row
        ids = {"agent": AGENT, "patient_id": patient.id, "appointment_id": appt.id}

        invoice = await s.scalar(select(Invoice).where(Invoice.appointment_id == appt.id))
        if invoice is None:
            invoice = Invoice(
                appointment_id=appt.id, amount_sar=service.price_sar, status="pending", created_at=ctx.now()
            )
            s.add(invoice)
            await s.flush()
            emit(s, "invoice_created", **ids, payload=_facts(invoice))
        elif invoice.status != "pending" or await s.scalar(
            select(Event.id).where(
                Event.appointment_id == appt.id, Event.type.in_(("invoice_sent", "invoice_send_failed"))
            ).limit(1)
        ):
            return False

        if patient.telegram_chat_id is None:
            emit(s, "invoice_send_failed", **ids, payload={**_facts(invoice), "reason": "no_telegram"})
            await s.commit()
            return False
        text = (
            f"الحمدلله على السلامة {patient.name} 🌷\n"
            f"هذي فاتورة زيارتك لـ{CLINIC_NAME}:\n\n"
            f"الخدمة: {service.name}\n"
            f"الطبيب: {doctor.name}\n"
            f"الموعد: {ar_datetime(to_local(appt.starts_at))}\n"
            f"المبلغ: {ar_amount(invoice.amount_sar)} ريال\n"
            f"رقم الفاتورة: {ar_digits(invoice.id)}\n\n"
            f"{FAKE_NOTE}"
        )
        message_id = await ctx.messenger.send(patient.telegram_chat_id, text, _pay_keyboard(invoice))
        if message_id is None:
            emit(s, "invoice_send_failed", **ids, payload={**_facts(invoice), "reason": "telegram_error"})
        else:
            emit(s, "invoice_sent", **ids, payload={**_facts(invoice), "message_id": message_id})
        await s.commit()
        return message_id is not None


async def invoice_missed_visits(ctx: WorkerCtx) -> int:
    """Sweep: finished visits with no invoice, e.g. ended while the worker was off."""
    async with ctx.session_factory() as s:
        ids = list(
            (
                await s.scalars(
                    select(Event.appointment_id)
                    .where(
                        Event.type.in_(TRIGGER_EVENTS),
                        Event.appointment_id.is_not(None),
                        Event.created_at > ctx.now() - CATCH_UP,
                        ~exists().where(Invoice.appointment_id == Event.appointment_id),
                    )
                    .distinct()
                    .limit(BATCH_LIMIT)
                )
            ).all()
        )
    for appointment_id in ids:
        await invoice_visit(ctx, appointment_id)
    return len(ids)


# ---------------------------------------------------------------- payment


def _mark_paid(session: AsyncSession, invoice: Invoice, *, patient_id: int, method: str, now: datetime) -> None:
    invoice.status = "paid"
    invoice.paid_at = now
    emit(
        session, "invoice_paid", agent=AGENT, patient_id=patient_id, appointment_id=invoice.appointment_id,
        payload={**_facts(invoice), "method": method, "after_reminder": invoice.reminder_sent_at is not None},
    )


async def pay_at_clinic(session: AsyncSession, appointment_id: int, *, now: datetime | None = None) -> Invoice:
    """Staff recorded a payment made at the front desk. The caller commits."""
    row = (
        await session.execute(
            select(Invoice, Appointment.patient_id)
            .join(Appointment, Appointment.id == Invoice.appointment_id)
            .where(Invoice.appointment_id == appointment_id)
            .with_for_update(of=Invoice)
        )
    ).first()
    if row is None:
        raise BookingError("invoice_not_found", "This visit has no invoice")
    invoice, patient_id = row
    if invoice.status in ("paid", "cancelled"):
        raise BookingError("invoice_not_payable", f"Invoice is {invoice.status}")
    _mark_paid(session, invoice, patient_id=patient_id, method="clinic", now=now or now_utc())
    return invoice


async def pay(ctx: WorkerCtx, *, invoice_id: int, chat_id: int) -> str:
    """The patient tapped the pay button. Returns the text to show them."""
    async with ctx.session_factory() as s:
        row = (
            await s.execute(
                select(Invoice, Appointment, Patient, Service)
                .join(Appointment, Appointment.id == Invoice.appointment_id)
                .join(Patient, Patient.id == Appointment.patient_id)
                .join(Service, Service.id == Appointment.service_id)
                .where(Invoice.id == invoice_id)
                .with_for_update(of=Invoice)
            )
        ).first()
        if row is None or row[2].telegram_chat_id != chat_id:
            return "ما لقينا هذي الفاتورة 🙏"
        invoice, appt, patient, service = row
        if invoice.status == "paid":
            return f"الفاتورة رقم {ar_digits(invoice.id)} مدفوعة من قبل، شكرًا لك 🙏"
        if invoice.status == "cancelled":
            return f"الفاتورة رقم {ar_digits(invoice.id)} ملغاة، ما عليك شي 🙏"
        # The column predates the decision to fake payments; "fake_" marks these rows.
        invoice.moyasar_payment_id = f"fake_{uuid.uuid4().hex}"
        _mark_paid(s, invoice, patient_id=patient.id, method="fake", now=ctx.now())
        await s.commit()
        return (
            f"✅ تم الدفع، شكرًا {patient.name}!\n"
            f"{service.name}: {ar_amount(invoice.amount_sar)} ريال\n"
            f"رقم الفاتورة: {ar_digits(invoice.id)}\n\n"
            f"{FAKE_NOTE}"
        )


# ---------------------------------------------------------------- reminder


@dataclass
class ReminderResult:
    sent: int = 0
    failed: int = 0


def _reminder_due(now: datetime, remind_after: timedelta) -> tuple:
    failed_before = exists().where(
        Event.appointment_id == Invoice.appointment_id, Event.type == "payment_reminder_failed"
    )
    return (
        Invoice.status == "pending",
        Invoice.reminder_sent_at.is_(None),
        Invoice.created_at <= now - remind_after,
        Invoice.created_at > now - REMIND_MAX_AGE,
        Patient.telegram_chat_id.is_not(None),
        ~failed_before,
    )


async def remind_unpaid(ctx: WorkerCtx, *, remind_after: timedelta = REMIND_AFTER) -> ReminderResult:
    """Sweep: one reminder per unpaid invoice."""
    result = ReminderResult()
    due = _reminder_due(ctx.now(), remind_after)
    async with ctx.session_factory() as s:
        ids = list(
            (
                await s.scalars(
                    select(Invoice.id)
                    .join(Appointment, Appointment.id == Invoice.appointment_id)
                    .join(Patient, Patient.id == Appointment.patient_id)
                    .where(*due)
                    .order_by(Invoice.id)
                    .limit(BATCH_LIMIT)
                )
            ).all()
        )
    for invoice_id in ids:
        async with ctx.session_factory() as s:
            # Re-check under a lock: the patient may have just paid, or another run has it.
            row = (
                await s.execute(
                    select(Invoice, Appointment, Patient, Service)
                    .join(Appointment, Appointment.id == Invoice.appointment_id)
                    .join(Patient, Patient.id == Appointment.patient_id)
                    .join(Service, Service.id == Appointment.service_id)
                    .where(Invoice.id == invoice_id, *due)
                    .with_for_update(of=Invoice, skip_locked=True)
                )
            ).first()
            if row is None:
                continue
            invoice, appt, patient, service = row
            text = (
                f"{await llm.reminder_line(ctx, service.name)}\n\n"
                f"الخدمة: {service.name}\n"
                f"المبلغ: {ar_amount(invoice.amount_sar)} ريال\n"
                f"رقم الفاتورة: {ar_digits(invoice.id)}\n\n"
                f"{FAKE_NOTE}"
            )
            message_id = await ctx.messenger.send(patient.telegram_chat_id, text, _pay_keyboard(invoice))
            ids_ = {"agent": AGENT, "patient_id": patient.id, "appointment_id": appt.id}
            if message_id is None:
                result.failed += 1
                emit(s, "payment_reminder_failed", **ids_, payload=_facts(invoice))
            else:
                result.sent += 1
                invoice.reminder_sent_at = ctx.now()
                emit(s, "payment_reminder_sent", **ids_, payload={**_facts(invoice), "message_id": message_id})
            await s.commit()
    return result
