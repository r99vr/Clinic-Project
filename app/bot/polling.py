"""Run the bot locally without a public URL: python -m app.bot.polling"""

import asyncio
import logging

from app.bot.dispatcher import build_bot, build_dispatcher
from app.bot.sender import TelegramMessenger
from app.config import settings
from app.db.session import SessionLocal
from app.scheduler import start_scheduler, stop_scheduler
from app.workers.agents import build_worker


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    bot, dp = build_bot(), build_dispatcher()
    await bot.delete_webhook(drop_pending_updates=True)
    start_scheduler(bot)
    worker = build_worker(SessionLocal, TelegramMessenger(bot)) if settings.workers_enabled else None
    if worker is not None:
        worker.start()
    try:
        await dp.start_polling(bot)
    finally:
        if worker is not None:
            await worker.stop()
        stop_scheduler()


if __name__ == "__main__":
    asyncio.run(main())
