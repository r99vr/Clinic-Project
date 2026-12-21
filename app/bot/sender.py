"""Send and edit Telegram messages from outside a handler (workers, agents).

Workers depend on the small `Messenger` protocol, not on aiogram, so tests can
pass a fake that records what would have been sent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Button:
    text: str
    data: str  # callback_data, at most 64 bytes


Keyboard = list[list[Button]]


class Messenger(Protocol):
    async def send(self, chat_id: int, text: str, buttons: Keyboard | None = None) -> int | None:
        """Send a message; return its message_id, or None if it failed."""

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        """Replace a message's text and remove its buttons. Never raises."""


def to_markup(buttons: Keyboard | None) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=b.text, callback_data=b.data) for b in row] for row in buttons]
    )


class TelegramMessenger:
    def __init__(self, bot: Bot):
        self.bot = bot

    async def send(self, chat_id: int, text: str, buttons: Keyboard | None = None) -> int | None:
        try:
            msg = await self.bot.send_message(chat_id, text, reply_markup=to_markup(buttons))
        except TelegramAPIError:
            log.warning("Telegram send to %s failed", chat_id, exc_info=True)
            return None
        return msg.message_id

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        try:
            await self.bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id, reply_markup=None)
        except TelegramAPIError:  # e.g. message too old or unchanged
            log.info("Telegram edit %s/%s failed", chat_id, message_id, exc_info=True)
