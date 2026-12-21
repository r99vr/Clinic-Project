from fastapi import FastAPI
from sqlalchemy import text

from app.db.session import SessionLocal

# TODO(reception thread): include `app.bot.webhook.router` and call
# `setup_bot(app)` / `shutdown_bot()` from a lifespan once that code lands.
app = FastAPI(title="Smart Dental Clinic")


@app.get("/api/health")
async def health() -> dict:
    async with SessionLocal() as session:
        await session.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}
