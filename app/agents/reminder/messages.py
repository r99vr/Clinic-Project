"""Reminder text: facts are formatted in code, the model only adds the wording.

The model never decides the day, time, doctor or service. It gets them as
fixed strings and must repeat the time string word for word; if it doesn't,
or the call fails, the fixed template is used.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime

from pydantic_ai import Agent
from pydantic_ai.models import Model

from app.agents.reception.faq import CLINIC_NAME
from app.config import settings
from app.services.booking import to_local

log = logging.getLogger(__name__)

AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
# Python weekday: Monday=0.
AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

# [GUESS] Max time we wait for the model before using the template.
LLM_TIMEOUT_SECONDS = 8.0
MAX_LEN = 500


def _period(hour: int) -> str:
    if hour < 12:
        return "الصبح"
    if hour < 15:
        return "الظهر"
    if hour < 18:
        return "العصر"
    if hour < 20:
        return "المغرب"
    return "الليل"


def format_when(starts_at: datetime, now: datetime) -> str:
    """e.g. "بكرة الثلاثاء ٤:٣٠ العصر" or "اليوم الأحد ٩ الليل"."""
    local, today = to_local(starts_at), to_local(now).date()
    days = (local.date() - today).days
    day = AR_DAYS[local.weekday()]
    if days == 0:
        day = f"اليوم {day}"
    elif days == 1:
        day = f"بكرة {day}"
    elif days == 2:
        day = f"بعد بكرة {day}"
    else:
        day = f"{day} {local.day}/{local.month}"
    hour12 = local.hour % 12 or 12
    clock = f"{hour12}:{local.minute:02d}" if local.minute else f"{hour12}"
    return f"{day} {clock} {_period(local.hour)}".translate(AR_DIGITS)


@dataclass(frozen=True)
class ReminderFacts:
    kind: str  # "24h" or "2h"
    patient_name: str
    service_name: str
    doctor_name: str
    when: str  # from format_when
    ask_confirm: bool  # True when the message carries the confirm/cancel buttons


def template(f: ReminderFacts) -> str:
    lead = "نذكّرك بموعدك بكرة" if f.kind == "24h" else "باقي على موعدك ساعتين تقريبًا"
    lines = [
        f"هلا {f.patient_name} 👋",
        f"{lead} في {CLINIC_NAME}:",
        f"🦷 {f.service_name} مع {f.doctor_name}",
        f"🕓 {f.when}",
    ]
    if f.ask_confirm:
        lines.append("تقدر تأكد حضورك أو تلغي من الأزرار تحت 👇")
    else:
        lines.append("ننتظرك، ولو صار عندك ظرف كلّمنا 🙏")
    return "\n".join(lines)


INSTRUCTIONS = f"""\
You write appointment reminders for "{CLINIC_NAME}", a dental clinic, sent on Telegram.
Write in friendly, short Saudi Arabic dialect, 3 to 5 short lines, at most one or two emojis.
Use the default masculine address; never guess the patient's gender.
You MUST copy the time text exactly as given (same words and digits) and name the service and the doctor exactly as given.
Never add any other date, time, price, address or medical advice.
If buttons=yes, end by asking them to confirm or cancel using the buttons below. If buttons=no, don't mention buttons.
Output only the message text."""

writer_agent = Agent(
    settings.llm_model,
    output_type=str,
    instructions=INSTRUCTIONS,
    defer_model_check=True,
    name="reminder",
)


def _prompt(f: ReminderFacts) -> str:
    kind = "the day before (24 hours)" if f.kind == "24h" else "about 2 hours before"
    return (
        f"Reminder sent: {kind}\n"
        f"Patient name: {f.patient_name}\n"
        f"Service: {f.service_name}\n"
        f"Doctor: {f.doctor_name}\n"
        f"Time text: {f.when}\n"
        f"buttons={'yes' if f.ask_confirm else 'no'}"
    )


def _valid(text: str, f: ReminderFacts) -> bool:
    return (
        0 < len(text) <= MAX_LEN
        and f.when in text
        and f.doctor_name in text
        and "{" not in text
    )


async def compose(f: ReminderFacts, *, model: Model | str | None = None, use_llm: bool | None = None) -> tuple[str, bool]:
    """Return (text, written_by_model)."""
    use_llm = settings.reminder_use_llm if use_llm is None else use_llm
    if not use_llm:
        return template(f), False
    try:
        result = await asyncio.wait_for(
            writer_agent.run(_prompt(f), model=model), timeout=LLM_TIMEOUT_SECONDS
        )
        text = (result.output or "").strip()
        if _valid(text, f):
            return text, True
        log.warning("Reminder text from the model failed checks; using the template")
    except Exception:
        log.exception("Reminder model call failed; using the template")
    return template(f), False
