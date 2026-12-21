"""Recall agent: every morning, writes to patients whose check-up date has come.

Who: patients.next_recall_date is today or earlier, and nothing is booked yet.
How often, the buttons and the booking: app/agents/outreach.py.
"""

from __future__ import annotations

from datetime import date

from pydantic_ai import Agent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import outreach
from app.agents.common import WorkerCtx
from app.agents.outreach import RECALL, Offer, RunResult
from app.config import settings
from app.db.models import Appointment, Patient, Service
from app.services.booking import to_local

opener_agent = Agent(
    settings.llm_model,
    output_type=str,
    name="recall_opener",
    defer_model_check=True,
    instructions=(
        "You write for a dental clinic's Telegram bot. A past patient is due for a routine visit. Write one or two "
        "short, warm sentences in Saudi Arabic dialect (max 35 words in total): greet them by name, say it has been "
        "the given time since their last visit, and that it's time for the given service. Friendly, not pushy. "
        "Never guess the patient's gender; use the default masculine address. No medical claims, warnings, prices, "
        "discounts, dates, times, doctor names or digits: free times are shown under your text. "
        "At most one emoji. Output only the text."
    ),
)


def since_last_visit(last: date | None, today: date) -> str:
    """Rough wording without digits, e.g. "ست شهور"."""
    if last is None:
        return "فترة"
    months = round((today - last).days / 30)
    if months < 1:
        return "كم أسبوع"
    if months >= 12:
        return "سنة" if months < 18 else "أكثر من سنة"
    return ["شهر", "شهرين", "ثلاث شهور", "أربع شهور", "خمس شهور", "ست شهور", "سبع شهور",
            "ثمان شهور", "تسع شهور", "عشر شهور", "أحد عشر شهر"][months - 1]


def recall_cycle(patient: Patient) -> str | None:
    return patient.next_recall_date.isoformat() if patient.next_recall_date else None


async def recall_service(session: AsyncSession, patient: Patient) -> Service | None:
    """The service the patient is due for. Only the date is stored, so work back from it:
    next_recall_date = last visit + that service's recall_days."""
    services = list(
        (await session.scalars(select(Service).where(Service.recall_days.is_not(None)).order_by(Service.id))).all()
    )
    if patient.last_visit_at and patient.next_recall_date:
        days = (patient.next_recall_date - patient.last_visit_at).days
        services = [sv for sv in services if sv.recall_days == days] or services
    if len(services) > 1:  # still unclear: what they last came for
        last = await session.scalar(
            select(Appointment.service_id)
            .where(
                Appointment.patient_id == patient.id,
                Appointment.status == "completed",
                Appointment.service_id.in_([sv.id for sv in services]),
            )
            .order_by(Appointment.starts_at.desc())
            .limit(1)
        )
        services = [sv for sv in services if sv.id == last] or services
    return services[0] if services else None


async def run_recall(ctx: WorkerCtx) -> RunResult:
    """One pass over everyone who is due. Safe to run again: limits are checked per patient."""
    today = to_local(ctx.now()).date()

    async def one(session: AsyncSession, patient_id: int) -> str:
        patient = await outreach.lock_patient(session, patient_id, skip_locked=True)
        if patient is None or patient.next_recall_date is None or patient.next_recall_date > today:
            return "skipped"
        # Someone who is coming in anyway doesn't need a nudge.
        if await outreach.upcoming_for(session, patient.id, ctx.now()) is not None:
            return "skipped"
        service = await recall_service(session, patient)
        if service is None:
            return "skipped"
        since = since_last_visit(patient.last_visit_at, today)

        async def opener() -> str:
            return await outreach.write_opener(
                opener_agent,
                f"Patient name: {patient.name}\nTime since last visit: {since}\nService: {service.name}",
                ctx=ctx,
                patient_name=patient.name,
                fallback=f"هلا {patient.name} 👋 مر على آخر زيارة لك {since}، وجا وقت {service.name}.",
            )

        return await outreach.deliver(
            ctx, session, RECALL, patient,
            Offer(cycle=patient.next_recall_date.isoformat(), service=service, opener=opener),
        )

    async with ctx.session_factory() as s:
        ids = (
            await s.scalars(
                select(Patient.id)
                .where(Patient.next_recall_date <= today)
                .order_by(Patient.telegram_chat_id.is_(None), Patient.next_recall_date, Patient.id)
            )
        ).all()
    return await outreach.run_each(ctx, RECALL, list(ids), one)
