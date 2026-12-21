"""One chat turn: load history, run the reception agent, save the turn."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from pydantic_ai import ModelMessagesTypeAdapter
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.reception.agent import ReceptionDeps, reception_agent
from app.db.models import Conversation
from app.services import booking

log = logging.getLogger(__name__)

# [GUESS] Remember the last 8 turns; older context is dropped to keep calls cheap.
HISTORY_TURNS = 8
# Hard stop per turn so a confused model can't loop on tools and burn credit.
TURN_LIMITS = UsageLimits(request_limit=8, tool_calls_limit=12)

FALLBACK_REPLY = "المعذرة، صار عندي خلل بسيط. جرّب ترسل رسالتك مرة ثانية بعد شوي 🙏"


async def load_history(session: AsyncSession, telegram_chat_id: int) -> list[ModelMessage]:
    rows = (
        await session.scalars(
            select(Conversation.message_json)
            .where(
                Conversation.telegram_chat_id == telegram_chat_id,
                Conversation.role == "assistant",
                Conversation.message_json.is_not(None),
            )
            .order_by(Conversation.id.desc())
            .limit(HISTORY_TURNS)
        )
    ).all()
    history: list[ModelMessage] = []
    for raw in reversed(rows):
        try:
            history.extend(ModelMessagesTypeAdapter.validate_python(raw))
        except Exception:  # an old or broken row should never block the chat
            log.warning("Skipping unreadable conversation row for chat %s", telegram_chat_id)
    return history


async def handle_message(
    *,
    telegram_chat_id: int,
    display_name: str,
    text: str,
    session_factory: async_sessionmaker[AsyncSession],
    model: Model | str | None = None,
    now: Callable[[], datetime] = booking.now_utc,
) -> str:
    async with session_factory() as s:
        patient, _created = await booking.get_or_register_patient(
            s, telegram_chat_id=telegram_chat_id, name=display_name
        )
        history = await load_history(s, telegram_chat_id)
        s.add(Conversation(patient_id=patient.id, telegram_chat_id=telegram_chat_id, role="user", content=text))
        await s.commit()
        patient_id, patient_name = patient.id, patient.name

    deps = ReceptionDeps(session_factory=session_factory, patient_id=patient_id, patient_name=patient_name, now=now)
    try:
        result = await reception_agent.run(
            text,
            deps=deps,
            message_history=history,
            model=model,
            usage_limits=TURN_LIMITS,
        )
    except Exception:
        log.exception("Reception agent failed for chat %s", telegram_chat_id)
        return FALLBACK_REPLY

    reply = (result.output or "").strip() or FALLBACK_REPLY
    async with session_factory() as s:
        s.add(
            Conversation(
                patient_id=patient_id,
                telegram_chat_id=telegram_chat_id,
                role="assistant",
                content=reply,
                message_json=ModelMessagesTypeAdapter.dump_python(result.new_messages(), mode="json"),
            )
        )
        await s.commit()
    return reply
