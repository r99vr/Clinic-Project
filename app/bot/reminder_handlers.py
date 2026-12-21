"""Telegram handlers for the reminder buttons (callback_data prefix "rm:")."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message

from app.agents.reminder.agent import (
    ButtonOutcome,
    ReminderCB,
    cancel_confirm_keyboard,
    cancel_from_button,
    check_active,
    confirm_from_button,
    reminder_keyboard,
)
from app.db.session import SessionLocal

log = logging.getLogger(__name__)

router = Router(name="reminder")


async def _close(query: CallbackQuery, outcome: ButtonOutcome) -> None:
    """Show the popup; if there is a footer, add it to the message and drop the buttons."""
    await query.answer(outcome.notice)
    msg = query.message
    if outcome.footer is None or not isinstance(msg, Message):
        return
    try:
        if msg.text:
            await msg.edit_text(f"{msg.text}\n\n{outcome.footer}", reply_markup=None)
        else:
            await msg.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:  # message too old or unchanged; the popup is enough
        log.info("Could not edit reminder message %s", msg.message_id)


@router.callback_query(ReminderCB.filter())
async def on_reminder_button(query: CallbackQuery, callback_data: ReminderCB, session_factory=None) -> None:
    factory = session_factory or SessionLocal
    chat_id = query.from_user.id  # reminders go to private chats, so this is the patient's chat
    appt_id = callback_data.appointment_id
    action = callback_data.action

    async with factory() as s:
        if action == "confirm":
            outcome = await confirm_from_button(s, telegram_chat_id=chat_id, appointment_id=appt_id)
            await s.commit()
            await _close(query, outcome)
        elif action == "cancel":
            outcome = await cancel_from_button(s, telegram_chat_id=chat_id, appointment_id=appt_id)
            await s.commit()
            await _close(query, outcome)
        elif action in ("ask", "keep"):
            blocked = await check_active(s, telegram_chat_id=chat_id, appointment_id=appt_id)
            await s.rollback()
            if blocked is not None:
                await _close(query, blocked)
                return
            keyboard = cancel_confirm_keyboard(appt_id) if action == "ask" else reminder_keyboard(appt_id)
            await query.answer("متأكد تبي تلغي؟" if action == "ask" else "تمام، الموعد باقي")
            if isinstance(query.message, Message):
                try:
                    await query.message.edit_reply_markup(reply_markup=keyboard)
                except TelegramBadRequest:
                    pass
        else:
            await query.answer()
