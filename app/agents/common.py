"""Shared plumbing for the worker agents (waitlist, reviews, ...).

Worker agents keep their logic in code; the model only writes or reads text.
Every model call has a timeout and a fixed fallback so a slow or failing model
never blocks a booking.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, TypeVar

from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.sender import Messenger
from app.db.models import Event
from app.services.booking import now_utc

log = logging.getLogger(__name__)

T = TypeVar("T")

# [GUESS] A worker's model call must finish within this many seconds.
LLM_TIMEOUT = 8.0
ONE_CALL = UsageLimits(request_limit=2)


@dataclass
class WorkerCtx:
    session_factory: async_sessionmaker[AsyncSession]
    messenger: Messenger
    model: Model | str | None = None  # None = settings.llm_model
    now: Callable[[], datetime] = field(default=now_utc)


async def ask_model(agent: Agent[Any, T], prompt: str, *, ctx: WorkerCtx, fallback: T) -> T:
    try:
        result = await asyncio.wait_for(
            agent.run(prompt, model=ctx.model, usage_limits=ONE_CALL), timeout=LLM_TIMEOUT
        )
        return result.output
    except Exception:
        log.warning("%s model call failed; using the fallback", agent.name, exc_info=True)
        return fallback


def emit(
    session: AsyncSession,
    type_: str,
    *,
    agent: str,
    patient_id: int | None = None,
    appointment_id: int | None = None,
    payload: dict | None = None,
) -> Event:
    event = Event(type=type_, agent=agent, patient_id=patient_id, appointment_id=appointment_id, payload=payload or {})
    session.add(event)
    return event
