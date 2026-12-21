from __future__ import annotations

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties

from app.bot.handlers import router
from app.bot.reminder_handlers import router as reminder_router
from app.bot.rate_limit import RateLimitMiddleware
from app.bot.worker_handlers import router as worker_router
from app.config import settings


def build_bot() -> Bot:
    # Plain text replies: the model's output must not be parsed as HTML/Markdown.
    return Bot(settings.telegram_bot_token, default=DefaultBotProperties(parse_mode=None))


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.message.outer_middleware(RateLimitMiddleware(settings.reception_max_messages_per_hour))
    # Button routers first; the reception router catches all remaining text.
    # Worker agents: their buttons, and typed answers to an open offer or a low rating
    # (anything else falls through to reception).
    dp.include_router(reminder_router)
    dp.include_router(worker_router)
    dp.include_router(router)
    return dp
