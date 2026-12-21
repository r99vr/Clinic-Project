"""Run the bot locally without a public URL: python -m app.bot.polling"""

import asyncio
import logging

from app.bot.dispatcher import build_bot, build_dispatcher


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    bot, dp = build_bot(), build_dispatcher()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
