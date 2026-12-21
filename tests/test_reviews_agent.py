"""Reviews agent: 4-5 stars get the Google link, 3 or less go to the manager."""

from datetime import datetime, timedelta

from sqlalchemy import select

from app.agents.common import WorkerCtx
from app.agents.reviews import service as rv
from app.db.models import Appointment, Event, Review
from app.services import booking
from tests.conftest import NOW
from tests.fakes import FakeMessenger, failing_model, model_returning


async def _paid_visit(session_factory) -> tuple[int, Event]:
    async with session_factory() as s:
        appt = await booking.book_appointment(s, patient_id=1, service_id=1, doctor_id=1,
                                              starts_at=datetime(2026, 12, 22, 16, 0), now=NOW)
        appt.status = "completed"
        s.add(Event(type="invoice_paid", agent="payment", patient_id=1, appointment_id=appt.id, payload={}))
        await s.commit()
        event = await s.scalar(select(Event).where(Event.type == "invoice_paid"))
    return appt.id, event


def _ctx(session_factory, model=None, now=None):
    return WorkerCtx(session_factory=session_factory, messenger=FakeMessenger(),
                     model=model or failing_model(), now=now or booking.now_utc)


async def test_paid_visit_gets_one_rating_request(session_factory):
    appt_id, event = await _paid_visit(session_factory)
    ctx = _ctx(session_factory)
    await rv.handle_paid(ctx, event)
    await rv.handle_paid(ctx, event)
    assert len(ctx.messenger.sent) == 1
    msg = ctx.messenger.sent[0]
    assert msg["chat_id"] == 111 and "تنظيف" in msg["text"]
    assert [b.data for b in msg["buttons"][0]] == [rv.rating_data(appt_id, n) for n in range(1, 6)]


async def test_high_rating_sends_google_link(session_factory, monkeypatch):
    monkeypatch.setattr(rv.settings, "google_review_url", "https://g.page/r/test/review")
    appt_id, _ = await _paid_visit(session_factory)
    ctx = _ctx(session_factory)
    reply = await rv.record_rating(ctx, appointment_id=appt_id, rating=5, chat_id=111)
    assert "https://g.page/r/test/review" in reply
    assert "سجّلنا تقييمك" in await rv.record_rating(ctx, appointment_id=appt_id, rating=1, chat_id=111)
    async with session_factory() as s:
        review = await s.scalar(select(Review))
        assert review.rating == 5 and review.google_link_sent and not review.manager_notified
        assert await s.scalar(select(Event.id).where(Event.type == "review_google_link_sent"))
    assert await rv.pending_comment_review(ctx, 111) is None


async def test_low_rating_comment_goes_privately_to_manager(session_factory, monkeypatch):
    monkeypatch.setattr(rv.settings, "google_review_url", "https://g.page/r/test/review")
    monkeypatch.setattr(rv.settings, "manager_telegram_chat_id", 999)
    appt_id, _ = await _paid_visit(session_factory)
    ctx = _ctx(session_factory, model=model_returning(
        {"category": "wait_time", "summary": "انتظر ٤٠ دقيقة بعد موعده"}))
    reply = await rv.record_rating(ctx, appointment_id=appt_id, rating=2, chat_id=111)
    assert "g.page" not in reply and "وش اللي ما عجبك" in reply

    review_id = await rv.pending_comment_review(ctx, 111)
    assert review_id is not None
    thanks = await rv.record_comment(ctx, review_id=review_id, text="انتظرت ٤٠ دقيقة بعد موعدي")
    assert "وصلت للمدير" in thanks
    [alert] = ctx.messenger.to(999)
    assert "وقت الانتظار" in alert["text"] and "انتظرت ٤٠ دقيقة" in alert["text"] and "أحمد" in alert["text"]
    assert ctx.messenger.to(111) == []  # nothing about it goes back to the patient
    async with session_factory() as s:
        review = await s.get(Review, review_id)
        assert review.category == "wait_time" and review.manager_notified and not review.google_link_sent
        ev = await s.scalar(select(Event).where(Event.type == "review_manager_alerted"))
        assert ev.payload["category"] == "wait_time"
    assert await rv.pending_comment_review(ctx, 111) is None


async def test_comment_classifier_fallback(session_factory):
    appt_id, _ = await _paid_visit(session_factory)
    ctx = _ctx(session_factory)  # model fails
    await rv.record_rating(ctx, appointment_id=appt_id, rating=1, chat_id=111)
    review_id = await rv.pending_comment_review(ctx, 111)
    await rv.record_comment(ctx, review_id=review_id, text="ما عجبني")
    async with session_factory() as s:
        review = await s.get(Review, review_id)
        assert review.category == "other" and review.manager_notified


async def test_silent_low_rating_reaches_manager_after_wait(session_factory, monkeypatch):
    monkeypatch.setattr(rv.settings, "manager_telegram_chat_id", 999)
    appt_id, _ = await _paid_visit(session_factory)
    ctx = _ctx(session_factory)
    await rv.record_rating(ctx, appointment_id=appt_id, rating=3, chat_id=111)
    assert await rv.alert_silent_low_ratings(ctx) == 0
    ctx.now = lambda: booking.now_utc() + rv.COMMENT_WAIT + timedelta(minutes=1)
    assert await rv.alert_silent_low_ratings(ctx) == 1
    assert "ما كتب ملاحظة" in ctx.messenger.to(999)[0]["text"]
    assert await rv.alert_silent_low_ratings(ctx) == 0


async def test_other_chat_cannot_rate(session_factory):
    appt_id, _ = await _paid_visit(session_factory)
    ctx = _ctx(session_factory)
    assert "ما لقينا" in await rv.record_rating(ctx, appointment_id=appt_id, rating=5, chat_id=222)
    async with session_factory() as s:
        assert await s.scalar(select(Review.id)) is None
        assert (await s.get(Appointment, appt_id)).status == "completed"
