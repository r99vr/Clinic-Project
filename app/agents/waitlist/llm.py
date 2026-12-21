"""The waitlist agent's two small model jobs: write the offer's opening line,
and read a typed answer to an open offer."""

from __future__ import annotations

import re
from typing import Literal

from pydantic_ai import Agent

from app.agents.common import WorkerCtx, ask_model
from app.agents.formatting import ar_digits
from app.config import settings

__all__ = ["ar_digits", "offer_opener", "read_answer"]

opener_agent = Agent(
    settings.llm_model,
    output_type=str,
    name="waitlist_opener",
    defer_model_check=True,
    instructions=(
        "You write for a dental clinic's Telegram bot. A patient on the waiting list is being told that a slot "
        "opened for the service they waited for. Write ONE short, warm line in Saudi Arabic dialect (max 15 words) "
        "that greets them by name and says a slot opened. Do not mention any date, day, time, doctor, price or "
        "number: those are added after your line. At most one emoji. Output only the line."
    ),
)

Answer = Literal["accept", "decline", "unclear"]

reader_agent = Agent(
    settings.llm_model,
    output_type=Answer,  # type: ignore[arg-type]
    name="waitlist_reader",
    defer_model_check=True,
    instructions=(
        "A dental clinic offered a patient a freed appointment slot on Telegram and asked if they want it. "
        "Classify the patient's reply (Saudi Arabic, maybe English): 'accept' if they want the slot, "
        "'decline' if they don't, 'unclear' for anything else (questions, other requests, greetings)."
    ),
)

_YES = re.compile(r"^\s*(أبيه|ابيه|ابغاه|أبغاه|ايوه|إيوه|ايه|إيه|اي|نعم|اكيد|أكيد|تمام|موافق|احجزه|احجزه لي|yes|ok)\s*[!.✅👍]*\s*$", re.I)
_NO = re.compile(r"^\s*(لا|لاء|لا شكرا|لا شكرًا|ما يناسبني|مايناسبني|ما ابيه|ما أبيه|no)\s*[!.]*\s*$", re.I)


def _fallback_opener(patient_name: str, service_name: str) -> str:
    return f"هلا {patient_name} 👋 فضى موعد {service_name} اللي كنت تنتظره!"


async def offer_opener(ctx: WorkerCtx, *, patient_name: str, service_name: str) -> str:
    fallback = _fallback_opener(patient_name, service_name)
    line = await ask_model(
        opener_agent, f"Patient name: {patient_name}\nService: {service_name}", ctx=ctx, fallback=fallback
    )
    line = (line or "").strip().splitlines()[0] if (line or "").strip() else ""
    # Guard: the model must not invent times or numbers, and must stay short.
    if not line or len(line) > 160 or re.search(r"[0-9٠-٩]", line):
        return fallback
    return line


async def read_answer(ctx: WorkerCtx, text: str) -> Answer:
    if _YES.match(text):
        return "accept"
    if _NO.match(text):
        return "decline"
    answer = await ask_model(reader_agent, text[:500], ctx=ctx, fallback="unclear")
    return answer if answer in ("accept", "decline", "unclear") else "unclear"
