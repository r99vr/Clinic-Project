"""Treatment-plan follow-up agent: every day, reminds patients of the next planned
step that isn't booked, and ticks steps off as visits are completed.

A step in treatment_plans.remaining_steps looks like
{"service_id": 4, "service": "...", "done": false}; steps are done in order.
How often, the buttons and the booking: app/agents/outreach.py.

Extra events: plan_step_done, plan_completed (payload.plan_id, title).
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta

from pydantic_ai import Agent
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import outreach
from app.agents.common import WorkerCtx, emit
from app.agents.outreach import PLAN_FOLLOWUP, Offer, RunResult
from app.config import settings
from app.db.models import Appointment, Event, Patient, Service, TreatmentPlan

TRIGGER_EVENTS = ("visit_completed",)
AGENT = PLAN_FOLLOWUP.agent

# [GUESS] Give the patient this long after the plan is made or a step is done
# to book by themselves before the first message.
GRACE = timedelta(days=2)

opener_agent = Agent(
    settings.llm_model,
    output_type=str,
    name="plan_followup_opener",
    defer_model_check=True,
    instructions=(
        "You write for a dental clinic's Telegram bot. A patient has a treatment plan whose next step isn't booked "
        "yet. Write one or two short, warm sentences in Saudi Arabic dialect (max 35 words in total): greet them by "
        "name, mention the plan, and say its next step is the given service and we'd like to book it. Encouraging, "
        "not pushy. If started=yes you may say they have already come part of the way. "
        "Never guess the patient's gender; use the default masculine address. No medical claims, advice, warnings "
        "about delaying, prices, dates, times, doctor names or digits: free times are shown under your text. "
        "At most one emoji. Output only the text."
    ),
)


def next_step(plan: TreatmentPlan) -> tuple[int, int] | None:
    """(index, service_id) of the first step that isn't done."""
    for i, step in enumerate(plan.remaining_steps or []):
        if not step.get("done"):
            return (i, step["service_id"]) if step.get("service_id") else None
    return None


def _cycle(plan_id: int, index: int) -> str:
    return f"{plan_id}:{index}"


async def plan_cycle(session: AsyncSession, *, plan_id: int, patient_id: int, service_id: int) -> str | None:
    """The cycle a button belongs to, or None if that step is no longer the next one."""
    plan = await session.get(TreatmentPlan, plan_id)
    if plan is None or plan.patient_id != patient_id or plan.status != "active":
        return None
    step = next_step(plan)
    return _cycle(plan.id, step[0]) if step is not None and step[1] == service_id else None


async def tick_done_steps(session: AsyncSession, plan: TreatmentPlan) -> None:
    """Mark steps done from the patient's completed visits since the plan was made.

    Each visit covers one step, so a plan with two fillings needs two visits.
    """
    rows = await session.execute(
        select(Appointment.service_id, func.count())
        .where(
            Appointment.patient_id == plan.patient_id,
            Appointment.status == "completed",
            Appointment.starts_at >= plan.created_at,
        )
        .group_by(Appointment.service_id)
    )
    steps = [dict(step) for step in plan.remaining_steps or []]
    visits = Counter({service_id: n for service_id, n in rows})
    visits.subtract(step.get("service_id") for step in steps if step.get("done"))
    changed = False
    for i, step in enumerate(steps):
        service_id = step.get("service_id")
        if step.get("done") or visits[service_id] <= 0:
            continue
        visits[service_id] -= 1
        step["done"] = changed = True
        emit(session, "plan_step_done", agent=AGENT, patient_id=plan.patient_id,
             payload={"plan_id": plan.id, "title": plan.title, "step": i,
                      "service_id": service_id, "service_name": step.get("service")})
    if not changed:
        return
    plan.remaining_steps = steps
    if all(step.get("done") for step in steps):
        plan.status = "completed"
        emit(session, "plan_completed", agent=AGENT, patient_id=plan.patient_id,
             payload={"plan_id": plan.id, "title": plan.title})


async def _lock_plan(session: AsyncSession, plan_id: int) -> TreatmentPlan | None:
    return await session.scalar(
        select(TreatmentPlan)
        .where(TreatmentPlan.id == plan_id, TreatmentPlan.status == "active")
        .with_for_update()
    )


async def handle_visit_completed(ctx: WorkerCtx, event: Event) -> None:
    async with ctx.session_factory() as s:
        ids = await s.scalars(
            select(TreatmentPlan.id)
            .where(TreatmentPlan.patient_id == event.patient_id, TreatmentPlan.status == "active")
            .order_by(TreatmentPlan.id)
        )
        for plan_id in ids.all():
            if (plan := await _lock_plan(s, plan_id)) is not None:
                await tick_done_steps(s, plan)
        await s.commit()


async def run_plan_followups(ctx: WorkerCtx) -> RunResult:
    """One pass over the active plans. Safe to run again: limits are checked per step."""

    async def one(session: AsyncSession, plan_id: int) -> str:
        patient_id = await session.scalar(select(TreatmentPlan.patient_id).where(TreatmentPlan.id == plan_id))
        patient = await outreach.lock_patient(session, patient_id, skip_locked=True) if patient_id else None
        plan = await _lock_plan(session, plan_id) if patient is not None else None
        if patient is None or plan is None:
            return "skipped"
        await tick_done_steps(session, plan)
        step = next_step(plan)
        if plan.status != "active" or step is None:
            return "skipped"
        index, service_id = step
        service = await session.get(Service, service_id)
        now = ctx.now()
        if service is None or await outreach.upcoming_for(session, patient.id, now, service_id) is not None:
            return "skipped"
        last_visit = await session.scalar(
            select(func.max(Appointment.ends_at)).where(
                Appointment.patient_id == patient.id, Appointment.status == "completed"
            )
        )
        if max(filter(None, (plan.created_at, last_visit))) > now - GRACE:
            return "skipped"

        async def opener() -> str:
            return await outreach.write_opener(
                opener_agent,
                f"Patient name: {patient.name}\nPlan: {plan.title}\nNext step: {service.name}\n"
                f"started={'yes' if index else 'no'}",
                ctx=ctx,
                patient_name=patient.name,
                fallback=f"هلا {patient.name} 👋 باقي لك خطوة في خطة «{plan.title}»، والجاية هي {service.name}.",
            )

        outcome = await outreach.deliver(
            ctx, session, PLAN_FOLLOWUP, patient,
            Offer(cycle=_cycle(plan.id, index), service=service, opener=opener, ref=plan.id,
                  doctor_id=plan.doctor_id, payload={"plan_id": plan.id, "title": plan.title}),
        )
        if outcome == "sent":
            plan.last_followup_at = now
        return outcome

    async with ctx.session_factory() as s:
        ids = (
            await s.scalars(
                select(TreatmentPlan.id)
                .join(Patient, Patient.id == TreatmentPlan.patient_id)
                .where(TreatmentPlan.status == "active")
                .order_by(Patient.telegram_chat_id.is_(None), TreatmentPlan.id)
            )
        ).all()
    return await outreach.run_each(ctx, PLAN_FOLLOWUP, list(ids), one)
