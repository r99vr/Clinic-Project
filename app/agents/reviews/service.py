"""Reviews agent: ask for a rating after the visit is paid, route the answer.

Rule from the plan: 4 or 5 stars -> send the Google review link. 3 or less ->
no link; ask what went wrong and send it privately to the manager. The model
only sorts the comment into a category and writes a one-line summary.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.agents.common import WorkerCtx, emit
from app.agents.formatting import ar_datetime, ar_digits
from app.agents.reviews import llm
from app.agents.reception.faq import CLINIC_NAME
from app.bot.sender import Button
from app.config import settings
from app.db.models import Appointment, Doctor, Event, Patient, Review, Service
from app.services.booking import as_utc_db, to_local

log = logging.getLogger(__name__)

AGENT = "reviews"
# [GUESS] The payment agent isn't built yet; it should write `invoice_paid`
# (appointment_id set) when Moyasar confirms a payment.
TRIGGER_EVENTS = ("invoice_paid",)
GOOD_RATING = 4
# [GUESS] How long we wait for a comment after a low rating before telling the
# manager with the rating alone.
COMMENT_WAIT = timedelta(minutes=20)
# [GUESS] A low rating's comment is only captured within this window.
COMMENT_WINDOW = timedelta(hours=6)

STARS = "⭐"


def rating_data(appointment_id: int, rating: int) -> str:
    return f"rv:{appointment_id}:{rating}"


async def handle_paid(ctx: WorkerCtx, event: Event) -> None:
    appointment_id = event.appointment_id or (event.payload or {}).get("appointment_id")
    if appointment_id:
        await request_review(ctx, appointment_id)


async def request_review(ctx: WorkerCtx, appointment_id: int) -> bool:
    """Send the rating question once per appointment. Returns True if sent now."""
    async with ctx.session_factory() as s:
        already = await s.scalar(
            select(Event.id).where(
                Event.agent == AGENT, Event.type == "review_requested", Event.appointment_id == appointment_id
            )
        )
        if already is not None or await s.scalar(select(Review.id).where(Review.appointment_id == appointment_id)):
            return False
        row = (
            await s.execute(
                select(Appointment, Patient, Service, Doctor)
                .join(Patient, Patient.id == Appointment.patient_id)
                .join(Service, Service.id == Appointment.service_id)
                .join(Doctor, Doctor.id == Appointment.doctor_id)
                .where(Appointment.id == appointment_id)
            )
        ).first()
        if row is None:
            return False
        appt, patient, service, doctor = row
        if patient.telegram_chat_id is None:
            emit(s, "review_skipped", agent=AGENT, patient_id=patient.id, appointment_id=appt.id,
                 payload={"reason": "no_telegram"})
            await s.commit()
            return False
        text = (
            f"شكرًا {patient.name} على زيارتك لـ{CLINIC_NAME} 🙏\n"
            f"كيف كانت تجربتك في موعد {service.name} مع {doctor.name}؟\n"
            "اختر من ١ إلى ٥ نجوم:"
        )
        chat_id = patient.telegram_chat_id
        patient_id = patient.id
    buttons = [[Button(f"{ar_digits(n)} {STARS}", rating_data(appointment_id, n)) for n in range(1, 6)]]
    message_id = await ctx.messenger.send(chat_id, text, buttons)
    async with ctx.session_factory() as s:
        emit(s, "review_requested", agent=AGENT, patient_id=patient_id, appointment_id=appointment_id,
             payload={"chat_id": chat_id, "message_id": message_id, "sent": message_id is not None})
        await s.commit()
    return message_id is not None


async def record_rating(ctx: WorkerCtx, *, appointment_id: int, rating: int, chat_id: int) -> str:
    """The patient tapped a star. Returns the text to show them."""
    if not 1 <= rating <= 5:
        return "التقييم لازم يكون من ١ إلى ٥."
    async with ctx.session_factory() as s:
        row = (
            await s.execute(
                select(Appointment, Patient)
                .join(Patient, Patient.id == Appointment.patient_id)
                .where(Appointment.id == appointment_id)
            )
        ).first()
        if row is None or row[1].telegram_chat_id != chat_id:
            return "ما لقينا هذي الزيارة 🙏"
        appt, patient = row
        if await s.scalar(select(Review.id).where(Review.appointment_id == appointment_id)):
            return "سجّلنا تقييمك من قبل، شكرًا لك 🙏"
        review = Review(appointment_id=appt.id, patient_id=patient.id, rating=rating)
        s.add(review)
        try:
            await s.flush()
        except IntegrityError:  # double tap
            await s.rollback()
            return "سجّلنا تقييمك من قبل، شكرًا لك 🙏"
        emit(s, "review_received", agent=AGENT, patient_id=patient.id, appointment_id=appt.id,
             payload={"review_id": review.id, "rating": rating})
        good = rating >= GOOD_RATING
        link = settings.google_review_url
        if good and link:
            review.google_link_sent = True
            emit(s, "review_google_link_sent", agent=AGENT, patient_id=patient.id, appointment_id=appt.id,
                 payload={"review_id": review.id, "rating": rating})
        await s.commit()

    stars = STARS * rating
    if good:
        if link:
            return (
                f"{stars}\nيسعدنا إن تجربتك كانت حلوة! 😊\n"
                f"لو تقدر تساعدنا بتقييم في قوقل، يفرق معنا كثير:\n{link}"
            )
        return f"{stars}\nيسعدنا إن تجربتك كانت حلوة! شكرًا لك 😊"
    return (
        f"{stars}\nنعتذر إن التجربة ما كانت مثل ما تستاهل 🙏\n"
        "وش اللي ما عجبك؟ اكتب لنا ملاحظتك هنا، وتوصل للمدير مباشرة وبشكل خاص."
    )


async def pending_comment_review(ctx: WorkerCtx, chat_id: int) -> int | None:
    """Id of this chat's low rating still waiting for a comment, if any."""
    now = ctx.now()
    async with ctx.session_factory() as s:
        return await s.scalar(
            select(Review.id)
            .join(Patient, Patient.id == Review.patient_id)
            .where(
                Patient.telegram_chat_id == chat_id,
                Review.rating < GOOD_RATING,
                Review.comment.is_(None),
                Review.manager_notified.is_(False),
                Review.created_at > now - COMMENT_WINDOW,
            )
            .order_by(Review.id.desc())
            .limit(1)
        )


async def record_comment(ctx: WorkerCtx, *, review_id: int, text: str) -> str:
    comment = text.strip()[:2000]
    feedback = await llm.classify(ctx, comment)
    async with ctx.session_factory() as s:
        review = await s.get(Review, review_id, with_for_update=True)
        if review is None or review.comment is not None or review.manager_notified:
            return "وصلتنا ملاحظتك، شكرًا لك 🙏"
        review.comment = comment
        review.category = feedback.category
        await s.commit()
    await notify_manager(ctx, review_id, summary=feedback.summary)
    return "شكرًا على ملاحظتك 🙏 وصلت للمدير، وبنتواصل معك إذا احتجنا."


async def notify_manager(ctx: WorkerCtx, review_id: int, *, summary: str | None = None) -> None:
    async with ctx.session_factory() as s:
        row = (
            await s.execute(
                select(Review, Patient, Appointment, Service, Doctor)
                .join(Patient, Patient.id == Review.patient_id)
                .join(Appointment, Appointment.id == Review.appointment_id)
                .join(Service, Service.id == Appointment.service_id)
                .join(Doctor, Doctor.id == Appointment.doctor_id)
                .where(Review.id == review_id)
                .with_for_update(of=Review)
            )
        ).first()
        if row is None or row[0].manager_notified:
            return
        review, patient, appt, service, doctor = row
        lines = [
            "⚠️ تقييم منخفض (خاص بالمدير)",
            f"المريض: {patient.name}" + (f" · {patient.phone}" if patient.phone else ""),
            f"الزيارة: {service.name} مع {doctor.name}، {ar_datetime(to_local(as_utc_db(appt.starts_at)))}",
            f"التقييم: {STARS * review.rating} ({ar_digits(review.rating)}/٥)",
        ]
        if review.category:
            lines.append(f"التصنيف: {llm.CATEGORY_AR.get(review.category, review.category)}")
        if summary:
            lines.append(f"الخلاصة: {summary}")
        lines.append(f"الملاحظة: {review.comment}" if review.comment else "الملاحظة: ما كتب ملاحظة.")
        review.manager_notified = True
        emit(
            s, "review_manager_alerted", agent=AGENT, patient_id=patient.id, appointment_id=appt.id,
            payload={
                "review_id": review.id, "rating": review.rating, "category": review.category,
                "summary": summary, "comment": review.comment,
                "sent_to_telegram": bool(settings.manager_telegram_chat_id),
            },
        )
        await s.commit()
        text = "\n".join(lines)
    if settings.manager_telegram_chat_id:
        await ctx.messenger.send(settings.manager_telegram_chat_id, text)


async def alert_silent_low_ratings(ctx: WorkerCtx) -> int:
    """Sweep: a low rating with no comment after COMMENT_WAIT goes to the manager as is."""
    now = ctx.now()
    async with ctx.session_factory() as s:
        ids = list(
            (
                await s.scalars(
                    select(Review.id).where(
                        Review.rating < GOOD_RATING,
                        Review.comment.is_(None),
                        Review.manager_notified.is_(False),
                        Review.created_at < now - COMMENT_WAIT,
                    )
                )
            ).all()
        )
    for review_id in ids:
        await notify_manager(ctx, review_id)
    return len(ids)
