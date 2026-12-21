from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.bot.webhook import router as telegram_router
from app.bot.webhook import get_bot, setup_bot, shutdown_bot
from app.db.session import SessionLocal
from app.scheduler import start_scheduler, stop_scheduler


@asynccontextmanager
async def lifespan(app: FastAPI):
    await setup_bot()
    start_scheduler(get_bot())
    yield
    stop_scheduler()
    await shutdown_bot()


app = FastAPI(title="Smart Dental Clinic", lifespan=lifespan)
app.include_router(telegram_router)


@app.get("/api/health")
async def health() -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}
