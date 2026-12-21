"""The payment agent's model job: one friendly opening line for the unpaid reminder.

The amount, service and button are fixed text, so the model can't get them wrong.
"""

from __future__ import annotations

from pydantic_ai import Agent

from app.agents.common import WorkerCtx, ask_model
from app.config import settings

FALLBACK = "نذكّرك بفاتورة زيارتك الأخيرة، يمكن انشغلت عنها 🙏"
MAX_LENGTH = 160

reminder_agent = Agent(
    settings.llm_model,
    output_type=str,
    name="payment_reminder",
    defer_model_check=True,
    instructions=(
        "You write one short, warm line in Saudi Arabic for a dental clinic, gently reminding a patient that the "
        "invoice for their last visit is still unpaid. Never pressure, blame or threaten. Address them in a "
        "gender-neutral way. No greeting with a name, no numbers, no amounts, no dates, no links. Output only the line."
    ),
)


async def reminder_line(ctx: WorkerCtx, service_name: str) -> str:
    line = (await ask_model(reminder_agent, f"Service: {service_name}", ctx=ctx, fallback=FALLBACK)).strip()
    if not line or "\n" in line or len(line) > MAX_LENGTH or "http" in line or any(c.isdigit() for c in line):
        return FALLBACK
    return line
