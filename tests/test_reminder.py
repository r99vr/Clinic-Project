"""Reminder agent: who gets reminded when, the buttons, and the webhook path end to end."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import AnswerCallbackQuery, EditMessageReplyMarkup, EditMessageText, SendMessage
from aiogram.types import Chat, Message
from fastapi import FastAPI
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import select

from app.agents.reminder import agent as reminder
from app.agents.reminder.messages import ReminderFacts, compose, format_when
from app.bot import webhook
from app.bot.dispatcher import build_dispatcher
from app.config import settings
from app.db.models import Appointment, Event
from tests.conftest import NOW

# Tuesday 22 Dec 2026, 17:00 Riyadh = 14:00 UTC (29h after NOW).
TUE_5PM = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)


class FakeSession(BaseSession):
    """Records Telegram API calls instead of sending them."""

    def __init__(self, fail_with: Exception | None = None):
        super().__init__()
        self.calls: list = []
        self.fail_with = fail_with
        self._next_id = 1000

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, SendMessage):
            if self.fail_with is not None:
                raise self.fail_with
            self._next_id += 1
            return Message(
                message_id=self._next_id,
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
            )
        if isinstance(method, (AnswerCallbackQuery, EditMessageReplyMarkup, EditMessageText)):
            return True
        raise AssertionError(f"unexpected call {method!r}")

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        raise NotImplementedError
        yield b""

    def of(self, kind):
        return [c for c in self.calls if isinstance(c, kind)]


def make_bot(**kw) -> tuple[Bot, FakeSession]:
    session = FakeSession(**kw)
    return Bot("42:TEST", session=session), session


async def add_appt(session_factory, *, starts_at, patient_id=1, status="booked", created_at=None) -> int:
    async with session_factory() as s:
        appt = Appointment(
            patient_id=patient_id, doctor_id=1, service_id=1, starts_at=starts_at,
            ends_at=starts_at + timedelta(minutes=30), status=status, source="telegram",
            created_at=created_at or NOW - timedelta(days=3),
        )
        s.add(appt)
        await s.commit()
        return appt.id


async def events(session_factory, type_=None) -> list[Event]:
    async with session_factory() as s:
        q = select(Event).order_by(Event.id)
        if type_:
            q = q.where(Event.type == type_)
        return list((await s.scalars(q)).all())


async def get_appt(session_factory, appt_id) -> Appointment:
    async with session_factory() as s:
        return await s.get(Appointment, appt_id)


# ---------------------------------------------------------------- wording


def test_format_when():
    assert format_when(TUE_5PM, NOW) == "بكرة الثلاثاء ٥ العصر"
    assert format_when(datetime(2026, 12, 21, 18, 30, tzinfo=timezone.utc), NOW) == "اليوم الاثنين ٩:٣٠ الليل"
    assert format_when(datetime(2026, 12, 24, 13, 0, tzinfo=timezone.utc), NOW) == "الخميس ٢٤/١٢ ٤ العصر"


FACTS = ReminderFacts(kind="24h", patient_name="أحمد", service_name="تنظيف", doctor_name="د. سارة",
                      when="بكرة الثلاثاء ٥ العصر", ask_confirm=True)


async def test_compose_uses_model_text_when_it_keeps_the_facts():
    good = "هلا أحمد، نذكرك بموعد تنظيف مع د. سارة بكرة الثلاثاء ٥ العصر. أكد أو ألغِ من الأزرار."
    model = FunctionModel(lambda m, i: ModelResponse(parts=[TextPart(good)]))
    assert await compose(FACTS, model=model, use_llm=True) == (good, True)


async def test_compose_falls_back_when_model_changes_the_time():
    model = FunctionModel(lambda m, i: ModelResponse(parts=[TextPart("موعدك بكرة ٦ المغرب مع د. سارة")]))
    text, by_model = await compose(FACTS, model=model, use_llm=True)
    assert not by_model and "بكرة الثلاثاء ٥ العصر" in text


async def test_compose_falls_back_when_model_errors():
    def boom(m, i):
        raise RuntimeError("down")
    text, by_model = await compose(FACTS, model=FunctionModel(boom), use_llm=True)
    assert not by_model and "د. سارة" in text


# ---------------------------------------------------------------- sending


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(settings, "reminder_use_llm", False)


async def test_24h_reminder_sent_once_with_buttons(session_factory):
    appt_id = await add_appt(session_factory, starts_at=TUE_5PM)
    bot, tg = make_bot()
    now = TUE_5PM - timedelta(hours=23)

    assert (await reminder.run_reminders(bot=bot, session_factory=session_factory, now=now)).sent == 1
    assert (await reminder.run_reminders(bot=bot, session_factory=session_factory, now=now)).sent == 0

    [msg] = tg.of(SendMessage)
    assert msg.chat_id == 111 and "د. سارة" in msg.text and "بكرة الثلاثاء ٥ العصر" in msg.text
    buttons = [b.callback_data for b in msg.reply_markup.inline_keyboard[0]]
    assert buttons == [f"rm:confirm:{appt_id}", f"rm:ask:{appt_id}"]
    [ev] = await events(session_factory, "reminder_sent")
    assert ev.agent == "reminder" and ev.payload["kind"] == "24h" and ev.appointment_id == appt_id
    assert (await get_appt(session_factory, appt_id)).reminder_24h_sent_at is not None


async def test_nothing_sent_too_early_or_for_cancelled(session_factory):
    await add_appt(session_factory, starts_at=TUE_5PM)  # 29h away from NOW
    await add_appt(session_factory, starts_at=TUE_5PM - timedelta(hours=5), status="cancelled", patient_id=2)
    bot, tg = make_bot()
    assert (await reminder.run_reminders(bot=bot, session_factory=session_factory, now=NOW)).sent == 0
    assert tg.of(SendMessage) == []


async def test_fresh_booking_waits_before_24h_reminder(session_factory):
    now = TUE_5PM - timedelta(hours=20)
    await add_appt(session_factory, starts_at=TUE_5PM, created_at=now - timedelta(minutes=10))
    bot, tg = make_bot()
    assert (await reminder.run_reminders(bot=bot, session_factory=session_factory, now=now)).sent == 0
    later = now + timedelta(hours=1)
    assert (await reminder.run_reminders(bot=bot, session_factory=session_factory, now=later)).sent == 1


async def test_2h_reminder_after_confirm_has_no_buttons(session_factory):
    appt_id = await add_appt(session_factory, starts_at=TUE_5PM, status="confirmed")
    bot, tg = make_bot()
    now = TUE_5PM - timedelta(minutes=110)
    assert (await reminder.run_reminders(bot=bot, session_factory=session_factory, now=now)).sent == 1
    [msg] = tg.of(SendMessage)
    assert msg.reply_markup is None and "ساعتين" in msg.text
    a = await get_appt(session_factory, appt_id)
    assert a.reminder_2h_sent_at is not None and a.reminder_24h_sent_at is not None
    # Nothing more to send for this appointment.
    assert (await reminder.run_reminders(bot=bot, session_factory=session_factory, now=now)).sent == 0


async def test_blocked_bot_is_marked_and_logged(session_factory):
    appt_id = await add_appt(session_factory, starts_at=TUE_5PM)
    bot, _ = make_bot(fail_with=TelegramForbiddenError(method=None, message="bot was blocked by the user"))
    now = TUE_5PM - timedelta(hours=23)
    res = await reminder.run_reminders(bot=bot, session_factory=session_factory, now=now)
    assert res.failed == 1 and res.sent == 0
    [ev] = await events(session_factory, "reminder_failed")
    assert ev.payload["error"] == "TelegramForbiddenError"
    assert (await get_appt(session_factory, appt_id)).reminder_24h_sent_at is not None


async def test_network_error_retries_next_run(session_factory):
    appt_id = await add_appt(session_factory, starts_at=TUE_5PM)
    bot, _ = make_bot(fail_with=ConnectionError("net down"))
    now = TUE_5PM - timedelta(hours=23)
    res = await reminder.run_reminders(bot=bot, session_factory=session_factory, now=now)
    assert res.sent == 0 and res.failed == 0
    assert (await get_appt(session_factory, appt_id)).reminder_24h_sent_at is None
    bot2, _ = make_bot()
    assert (await reminder.run_reminders(bot=bot2, session_factory=session_factory, now=now)).sent == 1


# ---------------------------------------------------------------- buttons, through the webhook


def callback_update(update_id: int, data: str, chat_id: int = 111) -> dict:
    user = {"id": chat_id, "is_bot": False, "first_name": "أحمد"}
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb{update_id}",
            "from": user,
            "chat_instance": "ci",
            "data": data,
            "message": {
                "message_id": 1001,
                "date": int(NOW.timestamp()),
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": 42, "is_bot": True, "first_name": "Clinic"},
                "text": "هلا أحمد 👋 نذكّرك بموعدك بكرة",
            },
        },
    }


@pytest.fixture(scope="module")
def dispatcher():
    # Routers are module-level and can join only one dispatcher, so build it once.
    return build_dispatcher()


@pytest.fixture
async def live_webhook(session_factory, dispatcher, monkeypatch):
    """The real FastAPI route + real dispatcher, with Telegram calls recorded."""
    bot, tg = make_bot()
    dp = dispatcher
    dp["session_factory"] = session_factory
    monkeypatch.setattr(webhook, "_bot", bot)
    monkeypatch.setattr(webhook, "_dp", dp)
    monkeypatch.setattr(webhook.settings, "telegram_webhook_secret", "s3cret")
    app = FastAPI()
    app.include_router(webhook.router)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def press(update_id: int, data: str, chat_id: int = 111):
        r = await client.post(webhook.WEBHOOK_PATH, json=callback_update(update_id, data, chat_id),
                              headers={"X-Telegram-Bot-Api-Secret-Token": "s3cret"})
        assert r.status_code == 200
        await asyncio.gather(*list(webhook._tasks))
        return tg

    yield press
    await client.aclose()


async def test_confirm_button_end_to_end(session_factory, live_webhook, monkeypatch):
    monkeypatch.setattr(reminder.booking, "now_utc", lambda: NOW)
    appt_id = await add_appt(session_factory, starts_at=TUE_5PM)
    tg = await live_webhook(1, f"rm:confirm:{appt_id}")

    assert (await get_appt(session_factory, appt_id)).status == "confirmed"
    [ev] = await events(session_factory, "appointment_confirmed")
    assert ev.agent == "reminder" and ev.payload["source"] == "reminder_button"
    [answer] = tg.of(AnswerCallbackQuery)
    assert "تم التأكيد" in answer.text
    [edit] = tg.of(EditMessageText)
    assert "تم تأكيد حضورك" in edit.text and edit.reply_markup is None


async def test_cancel_asks_first_then_cancels_and_frees_slot(session_factory, live_webhook, monkeypatch):
    monkeypatch.setattr(reminder.booking, "now_utc", lambda: NOW)
    appt_id = await add_appt(session_factory, starts_at=TUE_5PM)

    tg = await live_webhook(1, f"rm:ask:{appt_id}")
    assert (await get_appt(session_factory, appt_id)).status == "booked"
    [markup] = tg.of(EditMessageReplyMarkup)
    assert [b.callback_data for b in markup.reply_markup.inline_keyboard[0]] == [
        f"rm:cancel:{appt_id}", f"rm:keep:{appt_id}"]

    await live_webhook(2, f"rm:cancel:{appt_id}")
    assert (await get_appt(session_factory, appt_id)).status == "cancelled"
    [ev] = await events(session_factory, "appointment_cancelled")
    # The waitlist agent reacts to this event.
    assert ev.agent == "reminder" and ev.payload["source"] == "reminder_button"

    # Pressing confirm on the old message now just says it's cancelled.
    await live_webhook(3, f"rm:confirm:{appt_id}")
    assert (await get_appt(session_factory, appt_id)).status == "cancelled"
    assert "ملغي" in tg.of(AnswerCallbackQuery)[-1].text


async def test_other_patient_cannot_press_my_buttons(session_factory, live_webhook, monkeypatch):
    monkeypatch.setattr(reminder.booking, "now_utc", lambda: NOW)
    appt_id = await add_appt(session_factory, starts_at=TUE_5PM)  # belongs to chat 111
    tg = await live_webhook(1, f"rm:cancel:{appt_id}", chat_id=222)
    assert (await get_appt(session_factory, appt_id)).status == "booked"
    assert tg.of(AnswerCallbackQuery)[-1].text == "ما لقيت هالموعد"
    assert await events(session_factory, "appointment_cancelled") == []
