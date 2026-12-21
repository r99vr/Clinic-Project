from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.bot.webhook import router as telegram_router
from app.bot.webhook import get_bot, setup_bot, shutdown_bot
from app.config import settings
from app.dashboard.router import router as dashboard_router
from app.db.session import SessionLocal
from app.scheduler import start_scheduler, stop_scheduler
from app.workers.runner import EventWorker


@asynccontextmanager
async def lifespan(app: FastAPI):
    await setup_bot()
    start_scheduler(get_bot())
    worker: EventWorker | None = None
    bot = get_bot()
    if bot is not None and settings.workers_enabled:
        from app.bot.sender import TelegramMessenger
        from app.workers.agents import build_worker

        worker = build_worker(SessionLocal, TelegramMessenger(bot))
        worker.start()
    yield
    if worker is not None:
        await worker.stop()
    stop_scheduler()
    await shutdown_bot()


app = FastAPI(title="Smart Dental Clinic", lifespan=lifespan)
app.include_router(telegram_router)
app.include_router(dashboard_router)


@app.get("/api/health")
async def health() -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}
