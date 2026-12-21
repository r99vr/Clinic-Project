"""Telegram webhook for FastAPI.

Wire it in app/main.py:

    from app.bot.webhook import router as telegram_router, setup_bot, shutdown_bot
    app.include_router(telegram_router)
    # in lifespan: await setup_bot() on startup, await shutdown_bot() on shutdown
"""

from __future__ import annotations

import asyncio
import hmac
import logging

from aiogram import Bot, Dispatcher
from aiogram.types import Update
from fastapi import APIRouter, Header, HTTPException, Request, Response

from app.bot.dispatcher import build_bot, build_dispatcher
from app.config import settings

log = logging.getLogger(__name__)

WEBHOOK_PATH = "/telegram/webhook"
router = APIRouter()

_bot: Bot | None = None
_dp: Dispatcher | None = None
_tasks: set[asyncio.Task] = set()


async def setup_bot() -> None:
    global _bot, _dp
    if not settings.telegram_bot_token:
        log.warning("TELEGRAM_BOT_TOKEN is empty; the bot is off")
        return
    _bot, _dp = build_bot(), build_dispatcher()
    if settings.public_base_url:
        await _bot.set_webhook(
            settings.public_base_url.rstrip("/") + WEBHOOK_PATH,
            secret_token=settings.telegram_webhook_secret or None,
            allowed_updates=_dp.resolve_used_update_types(),
            drop_pending_updates=True,
        )
        log.info("Telegram webhook set")
    else:
        log.warning("PUBLIC_BASE_URL is empty; webhook not set (use `python -m app.bot.polling` locally)")


def get_bot() -> Bot | None:
    """The running bot, for agents that message patients outside a handler."""
    return _bot


async def shutdown_bot() -> None:
    if _tasks:
        await asyncio.wait(_tasks, timeout=10)
    if _bot is not None:
        await _bot.session.close()


async def _process(update: Update) -> None:
    assert _bot is not None and _dp is not None
    try:
        await _dp.feed_update(_bot, update)
    except Exception:
        log.exception("Failed to handle Telegram update %s", update.update_id)


@router.post(WEBHOOK_PATH, include_in_schema=False)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> Response:
    if _bot is None or _dp is None:
        raise HTTPException(status_code=503, detail="bot not configured")
    secret = settings.telegram_webhook_secret
    if secret and not hmac.compare_digest(x_telegram_bot_api_secret_token or "", secret):
        raise HTTPException(status_code=403)
    update = Update.model_validate(await request.json(), context={"bot": _bot})
    # Answer Telegram at once; the model call can take several seconds and
    # Telegram would otherwise retry the same update.
    task = asyncio.create_task(_process(update))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return Response(status_code=200)
