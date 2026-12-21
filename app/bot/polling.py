"""Run the bot locally without a public URL: python -m app.bot.polling"""

import asyncio
import logging

from app.bot.dispatcher import build_bot, build_dispatcher
from app.scheduler import start_scheduler, stop_scheduler


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    bot, dp = build_bot(), build_dispatcher()
    await bot.delete_webhook(drop_pending_updates=True)
    start_scheduler(bot)
    try:
        await dp.start_polling(bot)
    finally:
        stop_scheduler()


if __name__ == "__main__":
    asyncio.run(main())
