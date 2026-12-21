"""Run one reminder sweep by hand: python -m app.agents.reminder"""

import asyncio
import logging

from app.agents.reminder.agent import run_reminders
from app.bot.dispatcher import build_bot
from app.db.session import SessionLocal


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    bot = build_bot()
    try:
        print(await run_reminders(bot=bot, session_factory=SessionLocal))
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
