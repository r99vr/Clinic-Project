"""Telegram handlers for the worker agents' buttons and typed answers.

- "wl:a:<waitlist_id>" / "wl:d:<waitlist_id>": accept / decline a waitlist offer.
- "rc:..." / "pf:...": recall and treatment-plan messages (see app/agents/outreach.py).
- "py:<invoice_id>": the (fake) pay button on an invoice.
- "rv:<appointment_id>:<rating>": a star rating.
- A typed message while an offer is open, or right after a low rating, is
  handled here; anything else falls through to the reception agent.
"""

from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.types import CallbackQuery, Message

from app.agents import outreach
from app.agents.common import WorkerCtx
from app.agents.payment import service as payment
from app.agents.reviews import service as reviews
from app.agents.waitlist import llm as waitlist_llm
from app.agents.waitlist import service as waitlist
from app.bot.sender import Keyboard, TelegramMessenger, to_markup
from app.db.session import SessionLocal

log = logging.getLogger(__name__)

router = Router(name="workers")


def _ctx(bot) -> WorkerCtx:
    return WorkerCtx(session_factory=SessionLocal, messenger=TelegramMessenger(bot))


async def _finish(cb: CallbackQuery, text: str, buttons: Keyboard | None = None) -> None:
    await cb.answer()
    if cb.message is not None:
        try:
            await cb.message.edit_text(text, reply_markup=to_markup(buttons))
        except Exception:  # message too old to edit: send instead
            await cb.message.answer(text, reply_markup=to_markup(buttons))


@router.callback_query(F.data.startswith("wl:"))
async def on_waitlist_button(cb: CallbackQuery) -> None:
    try:
        _, action, raw_id = (cb.data or "").split(":")
        waitlist_id = int(raw_id)
    except ValueError:
        await cb.answer()
        return
    ctx = _ctx(cb.bot)
    chat_id = cb.from_user.id if cb.message is None else cb.message.chat.id
    if action == "a":
        text = await waitlist.accept(ctx, waitlist_id=waitlist_id, chat_id=chat_id)
    else:
        text = await waitlist.decline(ctx, waitlist_id=waitlist_id, chat_id=chat_id)
    await _finish(cb, text)


@router.callback_query(F.data.startswith("py:"))
async def on_pay_button(cb: CallbackQuery) -> None:
    try:
        invoice_id = int((cb.data or "").removeprefix("py:"))
    except ValueError:
        await cb.answer()
        return
    chat_id = cb.from_user.id if cb.message is None else cb.message.chat.id
    await _finish(cb, await payment.pay(_ctx(cb.bot), invoice_id=invoice_id, chat_id=chat_id))


@router.callback_query(F.data.startswith("rv:"))
async def on_rating_button(cb: CallbackQuery) -> None:
    try:
        _, raw_appt, raw_rating = (cb.data or "").split(":")
        appointment_id, rating = int(raw_appt), int(raw_rating)
    except ValueError:
        await cb.answer()
        return
    chat_id = cb.from_user.id if cb.message is None else cb.message.chat.id
    text = await reviews.record_rating(_ctx(cb.bot), appointment_id=appointment_id, rating=rating, chat_id=chat_id)
    await _finish(cb, text)


@router.callback_query(F.data.startswith("rc:") | F.data.startswith("pf:"))
async def on_outreach_button(cb: CallbackQuery) -> None:
    chat_id = cb.from_user.id if cb.message is None else cb.message.chat.id
    reply = await outreach.press(_ctx(cb.bot), data=cb.data or "", chat_id=chat_id)
    await _finish(cb, reply.text, reply.buttons)


@router.message(F.text)
async def on_text_for_workers(message: Message) -> None:
    ctx = _ctx(message.bot)
    chat_id = message.chat.id
    text = message.text or ""

    review_id = await reviews.pending_comment_review(ctx, chat_id)
    if review_id is not None:
        await message.answer(await reviews.record_comment(ctx, review_id=review_id, text=text))
        return

    waitlist_id = await waitlist.open_offer_for_chat(ctx, chat_id)
    if waitlist_id is not None:
        answer = await waitlist_llm.read_answer(ctx, text)
        if answer == "accept":
            await message.answer(await waitlist.accept(ctx, waitlist_id=waitlist_id, chat_id=chat_id))
            return
        if answer == "decline":
            await message.answer(await waitlist.decline(ctx, waitlist_id=waitlist_id, chat_id=chat_id))
            return
    raise SkipHandler  # let the reception agent answer
