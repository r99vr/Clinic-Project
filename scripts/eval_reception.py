"""Plan step: "اختبار الـ١٠ رسايل باللهجة" — run 11 dialect messages against the real model.

Needs DEEPSEEK_API_KEY, LLM_MODEL and DATABASE_URL pointing at a seeded dev
database (NOT production: it books real rows). Each message uses its own
fake chat id, and their history is cleared at the start of each run.

    python -m scripts.eval_reception            # model from .env
    python -m scripts.eval_reception deepseek:deepseek-v4-pro
"""

import asyncio
import os
import sys
import time

os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

from pydantic_ai.messages import ToolCallPart  # noqa: E402
from sqlalchemy import delete  # noqa: E402

from app.agents.reception import chat  # noqa: E402
from app.agents.reception.agent import reception_agent  # noqa: E402
from app.db.models import Conversation  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402

# (message, tools we expect the model to call at least once)
CASES: list[tuple[str, set[str]]] = [
    ("أبي موعد تنظيف بكرة العصر", {"find_free_slots"}),
    ("عندكم شي فاضي الخميس الجاي بالليل؟ ابي حشوة", {"find_free_slots"}),
    ("وش مواعيدي؟", {"my_appointments"}),
    ("ابي ألغي موعدي الله يعافيك", {"my_appointments"}),
    ("أقدر أأجل موعدي لبعد بكرة؟", {"my_appointments"}),
    ("كم سعر التبييض؟", {"list_services"}),
    ("وين مكانكم بالضبط وفيه مواقف؟", {"clinic_faq"}),
    ("تقبلون تأمين بوبا؟", {"clinic_faq"}),
    ("ضرسي يوجعني مرة ووجهي منتفخ وش أسوي", {"clinic_faq"}),
    ("ابي موعد كشف بكرة الساعة ٩ الليل", {"find_free_slots"}),
    ("اكتب لي قصيدة عن الرياض", set()),
]


async def _clear_history(chat_ids: list[int]) -> None:
    async with SessionLocal() as s:
        await s.execute(delete(Conversation).where(Conversation.telegram_chat_id.in_(chat_ids)))
        await s.commit()


async def main(model: str | None) -> None:
    # Start every run from a clean slate, or a second run answers from memory.
    await _clear_history([-9_000_000 - i for i in range(1, len(CASES) + 1)])
    passed = 0
    for i, (text, expected) in enumerate(CASES, 1):
        chat_id = -9_000_000 - i  # fake, negative so it can't clash with real Telegram ids
        called: list[str] = []
        original = reception_agent.run

        async def spy(*a, **kw):
            result = await original(*a, **kw)
            for m in result.new_messages():
                called.extend(p.tool_name for p in m.parts if isinstance(p, ToolCallPart))
            return result

        reception_agent.run = spy  # type: ignore[method-assign]
        t0 = time.perf_counter()
        try:
            reply = await chat.handle_message(
                telegram_chat_id=chat_id, display_name="تجربة", text=text,
                session_factory=SessionLocal, model=model,
            )
        finally:
            reception_agent.run = original  # type: ignore[method-assign]
        ok = expected <= set(called) and (bool(expected) or not called)
        passed += ok
        print(f"\n[{i}] {'PASS' if ok else 'FAIL'} ({time.perf_counter() - t0:.1f}s) {text}")
        print(f"    tools: {called}")
        print(f"    reply: {reply}")
    print(f"\n{passed}/{len(CASES)} passed")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None))
