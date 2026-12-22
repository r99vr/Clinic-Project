"""API for the staff dashboard (web/). Everything lives under /api/dashboard."""

from __future__ import annotations

import asyncio
import hmac
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.agents.payment.service import pay_at_clinic
from app.bot.webhook import get_bot
from app.config import settings
from app.dashboard import queries
from app.dashboard.simulate import SimulateCtx, is_running, registered_jobs, simulate_day
from app.db.session import SessionLocal
from app.services.booking import BookingError
from app.services.visits import complete_visit

POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0


def require_token(
    x_dashboard_token: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> None:
    """If DASHBOARD_TOKEN is set, every call needs it (header, or ?token= for SSE)."""
    expected = settings.dashboard_token
    if not expected:
        return
    given = x_dashboard_token or token or ""
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="dashboard token required")


router = APIRouter(prefix="/api/dashboard", dependencies=[Depends(require_token)])


@router.get("/today")
async def get_today() -> dict:
    async with SessionLocal() as s:
        return await queries.today(s)


@router.post("/appointments/{appointment_id}/complete")
async def post_complete_visit(appointment_id: int) -> dict:
    """The "visit ended" button. The payment agent takes it from there."""
    async with SessionLocal() as s:
        try:
            appt = await complete_visit(s, appointment_id)
        except BookingError as exc:
            raise HTTPException(404 if exc.code == "appointment_not_found" else 409, detail=exc.code) from exc
        await s.commit()
        return {"id": appt.id, "status": appt.status}


@router.post("/appointments/{appointment_id}/pay")
async def post_pay_at_clinic(appointment_id: int) -> dict:
    """The "paid at the clinic" button (cash or card at the front desk)."""
    async with SessionLocal() as s:
        try:
            invoice = await pay_at_clinic(s, appointment_id)
        except BookingError as exc:
            raise HTTPException(404 if exc.code == "invoice_not_found" else 409, detail=exc.code) from exc
        await s.commit()
        return {"id": appointment_id, "invoice_status": invoice.status}


@router.get("/recovered")
async def get_recovered() -> dict:
    async with SessionLocal() as s:
        return await queries.recovered(s)


@router.get("/events")
async def get_events(
    after: int = 0, limit: int = Query(default=queries.FEED_LIMIT, le=200), agent: str | None = None
) -> list[dict]:
    async with SessionLocal() as s:
        return await queries.events_after(s, after, limit, agent)


@router.get("/agents")
async def get_agents() -> dict:
    """The seven agent cards. `on` is false when the bot isn't running, since every agent needs it."""
    async with SessionLocal() as s:
        return {"on": get_bot() is not None, "agents": await queries.agents(s)}


@router.get("/chains")
async def get_chains() -> list[dict]:
    async with SessionLocal() as s:
        return await queries.chains(s)


@router.get("/chats")
async def get_chats() -> list[dict]:
    async with SessionLocal() as s:
        return await queries.chats(s)


def _sse(event_id: int | None, kind: str, data: object) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.get("/stream")
async def stream(
    request: Request,
    after: int | None = None,
    after_chat: int | None = None,
    last_event_id: str | None = Header(default=None),
) -> StreamingResponse:
    """New events and chat messages as they land in the database (Server-Sent Events).

    Only `agent_event` carries an SSE id. After a reconnect the browser asks again from the
    original `after_chat`, so it may see a chat message twice and must skip ids it has.
    """
    if last_event_id and last_event_id.isdigit():
        after = int(last_event_id)
    if after is None:
        async with SessionLocal() as s:
            after = await queries.latest_event_id(s)
    if after_chat is None:
        async with SessionLocal() as s:
            after_chat = await queries.latest_chat_id(s)

    async def gen(cursor: int, chat_cursor: int) -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        idle = 0.0
        while not await request.is_disconnected():
            async with SessionLocal() as s:
                rows = await queries.events_after(s, cursor, 100)
                messages = await queries.chat_after(s, chat_cursor)
            for message in messages:
                chat_cursor = message["id"]
                yield _sse(None, "chat_message", message)
            for row in rows:
                cursor = row["id"]
                yield _sse(cursor, "agent_event", row)
            if rows or messages:
                idle = 0.0
            else:
                idle += POLL_SECONDS
                if idle >= HEARTBEAT_SECONDS:
                    idle = 0.0
                    yield ": keep-alive\n\n"
            await asyncio.sleep(POLL_SECONDS)

    return StreamingResponse(
        gen(after, after_chat),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/simulate-day")
async def simulate_info() -> dict:
    return {
        "running": is_running(),
        "jobs": [{"name": j.name, "label": j.label} for j in registered_jobs()],
    }


@router.post("/simulate-day")
async def post_simulate_day() -> dict:
    return await simulate_day(SimulateCtx(session_factory=SessionLocal, bot=get_bot()))
