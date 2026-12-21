"""Per-chat message limit, so nobody drains the model credit during the demo."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject

LIMIT_REPLY = "وصلت للحد المسموح من الرسايل لهالساعة 🙏 جرّب بعد شوي، أو كلّم العيادة مباشرة."


class RateLimitMiddleware(BaseMiddleware):
    """Sliding one-hour window per chat. In memory: fine for one api container."""

    def __init__(self, max_per_hour: int, window_seconds: float = 3600.0):
        self.max_per_hour = max_per_hour
        self.window = window_seconds
        self._hits: dict[int, deque[float]] = defaultdict(deque)
        self._warned: set[int] = set()

    def allow(self, chat_id: int, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        hits = self._hits[chat_id]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.max_per_hour:
            return False
        hits.append(now)
        self._warned.discard(chat_id)
        return True

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Message) and event.chat and not self.allow(event.chat.id):
            if event.chat.id not in self._warned:  # warn once, then stay quiet
                self._warned.add(event.chat.id)
                await event.answer(LIMIT_REPLY)
            return None
        return await handler(event, data)
