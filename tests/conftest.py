"""Tests run against a real Postgres (partial unique index, row locks, JSONB).

Set TEST_DATABASE_URL, e.g. postgresql+psycopg://postgres@localhost:5432/clinic_test
"""

import os
from datetime import datetime, time, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")

from app.db.models import Base, Doctor, Patient, Service  # noqa: E402

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg://postgres@localhost:5433/clinic_test")

# Monday 21 Dec 2026, 12:00 in Riyadh (09:00 UTC). Tomorrow is Tuesday.
NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
SUN_THU = [6, 0, 1, 2, 3]


@pytest.fixture(scope="session")
async def engine():
    eng = create_async_engine(TEST_DB)
    yield eng
    await eng.dispose()


@pytest.fixture
async def session_factory(engine):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        s.add_all(
            [
                Doctor(id=1, name="د. سارة", specialty="أسنان عامة", work_days=SUN_THU,
                       work_start=time(16), work_end=time(22)),
                Doctor(id=2, name="د. خالد", specialty="تقويم", work_days=SUN_THU,
                       work_start=time(16), work_end=time(22)),
                Doctor(id=3, name="د. متقاعد", specialty="أسنان عامة", work_days=SUN_THU,
                       work_start=time(16), work_end=time(22), is_active=False),
                Service(id=1, name="تنظيف", duration_minutes=30, price_sar=200, recall_days=180),
                Service(id=2, name="حشوة", duration_minutes=60, price_sar=350, recall_days=None),
                Service(id=3, name="متابعة تقويم", duration_minutes=30, price_sar=300, recall_days=30,
                        doctor_ids=[2]),
                Patient(id=1, name="أحمد", telegram_chat_id=111),
                Patient(id=2, name="نورة", telegram_chat_id=222),
            ]
        )
        await s.commit()
        for table in ("doctors", "services", "patients"):
            await s.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), 100)"))
        await s.commit()
    return factory


@pytest.fixture
async def session(session_factory):
    async with session_factory() as s:
        yield s
