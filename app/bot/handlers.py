"""Telegram handlers: every text message goes to the reception agent."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import Message
from aiogram.utils.chat_action import ChatActionSender

from app.agents.reception.chat import handle_message
from app.agents.reception.faq import CLINIC_NAME
from app.db.session import SessionLocal
from app.services import booking

router = Router(name="reception")

# [GUESS] Max length of one patient message passed to the model.
MAX_TEXT = 1000


def _display_name(message: Message) -> str:
    user = message.from_user
    if user is None:
        return "مراجع"
    return (user.full_name or user.first_name or "مراجع")[:200]


@router.message(CommandStart())
async def on_start(message: Message) -> None:
    async with SessionLocal() as s:
        patient, _ = await booking.get_or_register_patient(
            s, telegram_chat_id=message.chat.id, name=_display_name(message)
        )
        await s.commit()
    await message.answer(
        f"هلا {patient.name} 👋\n"
        f"معك استقبال {CLINIC_NAME}.\n"
        "تقدر تكتب لي طلبك بكلامك، مثلًا:\n"
        "• «أبي موعد تنظيف بكرة العصر»\n"
        "• «وش مواعيدي؟»\n"
        "• «أبي أأجل موعدي للخميس»\n"
        "• «وين مكانكم؟»"
    )


@router.message(F.text)
async def on_text(message: Message) -> None:
    async with ChatActionSender.typing(chat_id=message.chat.id, bot=message.bot):
        reply = await handle_message(
            telegram_chat_id=message.chat.id,
            display_name=_display_name(message),
            text=(message.text or "")[:MAX_TEXT],
            session_factory=SessionLocal,
        )
    await message.answer(reply)


@router.message()
async def on_other(message: Message) -> None:
    await message.answer("أقدر أساعدك بالرسايل المكتوبة بس 🙏 اكتب لي وش تحتاج.")
