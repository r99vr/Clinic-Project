"""Dashboard queries and the "simulate day" runner."""

from datetime import datetime, timedelta, timezone

from app.dashboard import queries, simulate
from app.db.models import Appointment, Conversation, Event, Invoice, Waitlist
from tests.conftest import NOW

# 18:00 and 19:00 Riyadh on Monday 21 Dec (= 15:00 / 16:00 UTC).
TODAY_6PM = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)


def _appt(i, *, starts, source="telegram", status="booked", service_id=1, doctor_id=1, created=None):
    return Appointment(
        id=i, patient_id=1, doctor_id=doctor_id, service_id=service_id,
        starts_at=starts, ends_at=starts + timedelta(minutes=30),
        status=status, source=source, created_at=created or NOW - timedelta(days=1),
    )


async def test_today_lists_only_todays_appointments_in_clinic_time(session):
    session.add_all([
        _appt(1, starts=TODAY_6PM),
        _appt(2, starts=TODAY_6PM + timedelta(hours=1), status="confirmed", doctor_id=2),
        _appt(3, starts=TODAY_6PM + timedelta(hours=2), status="cancelled"),
        # 23:30 UTC on the 21st is already the 22nd in Riyadh.
        _appt(4, starts=datetime(2026, 12, 21, 21, 30, tzinfo=timezone.utc)),
    ])
    await session.commit()

    data = await queries.today(session, NOW)

    assert data["date"] == "2026-12-21"
    assert [a["id"] for a in data["appointments"]] == [1, 2, 3]
    assert data["appointments"][0]["starts_at"] == "2026-12-21T18:00+03:00"
    assert data["summary"] == {
        "total": 2, "confirmed": 1, "booked": 1, "completed": 0, "cancelled": 1, "no_show": 0,
        "expected_sar": 400.0,
    }
    working = {d["id"]: d["works_today"] for d in data["doctors"]}
    assert working == {1: True, 2: True}  # the inactive doctor is left out


async def test_recovered_counts_agent_bookings_and_reminded_payments(session):
    session.add_all([
        _appt(1, starts=TODAY_6PM, source="waitlist", created=NOW - timedelta(minutes=5)),  # today, 200
        _appt(2, starts=TODAY_6PM + timedelta(days=3), source="recall", service_id=2),  # 350
        _appt(3, starts=TODAY_6PM + timedelta(days=4), source="waitlist", status="cancelled"),
        _appt(4, starts=TODAY_6PM + timedelta(days=5), source="telegram"),
        _appt(5, starts=TODAY_6PM - timedelta(days=60), source="waitlist",
              created=NOW - timedelta(days=61)),  # outside the window
        _appt(6, starts=NOW - timedelta(days=2), status="completed"),
    ])
    await session.flush()
    session.add(Invoice(appointment_id=6, amount_sar=300, status="paid",
                        reminder_sent_at=NOW - timedelta(days=1), paid_at=NOW - timedelta(hours=20)))
    await session.commit()

    data = await queries.recovered(session, NOW)

    by_key = {i["key"]: i for i in data["items"]}
    assert by_key["waitlist"] == {"key": "waitlist", "label": "تعبئة المواعيد الملغاة", "count": 1, "amount_sar": 200.0}
    assert by_key["recall"]["amount_sar"] == 350.0
    assert by_key["payment_reminder"]["amount_sar"] == 300.0
    assert by_key["plan_followup"]["count"] == 0
    assert data["total_sar"] == 850.0
    assert data["today_sar"] == 200.0


async def test_events_after_joins_names_and_pages_forward(session):
    session.add(_appt(1, starts=TODAY_6PM))
    await session.flush()
    session.add_all([
        Event(type="appointment_booked", agent="reception", patient_id=1, appointment_id=1, payload={}),
        Event(type="reminder_sent", agent="reminder", patient_id=1, appointment_id=1, payload={"kind": "2h"}),
        Event(type="day_simulated", agent="dashboard", payload={}),
    ])
    await session.commit()

    latest = await queries.events_after(session, 0, limit=2)
    assert [e["type"] for e in latest] == ["reminder_sent", "day_simulated"]  # oldest first

    first_id = (await queries.events_after(session, 0))[0]["id"]
    newer = await queries.events_after(session, first_id)
    assert [e["type"] for e in newer] == ["reminder_sent", "day_simulated"]
    assert newer[0]["patient"] == "أحمد"
    assert newer[0]["service"] == "تنظيف"
    assert newer[0]["doctor"] == "د. سارة"
    assert newer[0]["starts_at"] == "2026-12-21T18:00+03:00"
    assert await queries.latest_event_id(session) == newer[-1]["id"]


async def test_simulate_day_runs_jobs_and_logs_events(session_factory, monkeypatch):
    monkeypatch.setattr(simulate, "_JOBS", {})
    monkeypatch.setattr(simulate, "_register_builtin", lambda: None)  # only the jobs below
    calls = []

    async def good(ctx):
        calls.append("good")
        return {"sent": 2}

    async def broken(ctx):
        raise RuntimeError("boom")

    async def needs_bot(ctx):
        calls.append("bot")

    simulate.register_simulated_job("good", "جيد", good, needs_bot=False)
    simulate.register_simulated_job("broken", "معطل", broken, needs_bot=False)
    simulate.register_simulated_job("reminders", "التذكير", needs_bot)

    result = await simulate.simulate_day(simulate.SimulateCtx(session_factory=session_factory, bot=None))

    assert calls == ["good"]
    assert [(j["name"], j["status"]) for j in result["jobs"]] == [
        ("good", "ok"), ("broken", "error"), ("reminders", "skipped"),
    ]
    assert result["jobs"][0]["result"] == {"sent": 2}
    async with session_factory() as s:
        from sqlalchemy import select

        types = (await s.scalars(select(Event.type).order_by(Event.id))).all()
    assert types == ["day_simulation_started", "day_simulated"]


async def test_chains_follow_one_appointment_across_agents(session):
    session.add_all([
        _appt(1, starts=TODAY_6PM, status="cancelled"),
        _appt(2, starts=TODAY_6PM + timedelta(hours=1), status="cancelled"),
        _appt(3, starts=TODAY_6PM + timedelta(days=1)),
        _appt(4, starts=TODAY_6PM, source="waitlist", service_id=2),
        _appt(5, starts=TODAY_6PM + timedelta(days=2)),
    ])
    await session.flush()

    async def log(type_, agent, appointment_id, payload=None):
        session.add(Event(type=type_, agent=agent, patient_id=1, appointment_id=appointment_id, payload=payload or {}))
        await session.flush()

    await log("appointment_booked", "reception", 5)  # a single old step: left out
    await log("appointment_cancelled", "reminder", 1)
    await log("waitlist_offer_sent", "waitlist", 1)
    await log("waitlist_slot_filled", "waitlist", 1, {"new_appointment_id": 4})
    # Moved from 2 to 3: the freed slot is 2, and that is where the waitlist agent works.
    await log("appointment_rescheduled", "reception", 3, {"old": {"appointment_id": 2}, "new": {"appointment_id": 3}})
    await log("waitlist_slot_unfilled", "waitlist", 2)
    await log("invoice_created", "payment", 3)  # hidden
    await session.commit()

    chains = await queries.chains(session)

    assert [(c["appointment_id"], [e["type"] for e in c["events"]]) for c in chains] == [
        (2, ["appointment_rescheduled", "waitlist_slot_unfilled"]),
        (1, ["appointment_cancelled", "waitlist_offer_sent", "waitlist_slot_filled"]),
    ]
    assert chains[1]["events"][-1]["refilled_sar"] == 350.0


async def test_agents_counts_today_and_ignores_expired_offers(session):
    session.add_all([
        _appt(1, starts=TODAY_6PM),
        _appt(2, starts=TODAY_6PM + timedelta(days=5)),
        Waitlist(patient_id=1, service_id=1, position=1, status="offered", offered_at=NOW - timedelta(minutes=2)),
        Waitlist(patient_id=2, service_id=1, position=2, status="offered", offered_at=NOW - timedelta(hours=2)),
        Conversation(patient_id=1, telegram_chat_id=111, role="user", content="هلا", created_at=NOW),
        Conversation(patient_id=1, telegram_chat_id=111, role="assistant", content="حياك", created_at=NOW),
    ])
    await session.flush()
    session.add_all([
        Event(type="reminder_sent", agent="reminder", appointment_id=1, payload={}, created_at=NOW - timedelta(days=1)),
        Event(type="reminder_sent", agent="reminder", appointment_id=1, payload={}, created_at=NOW),
        Event(type="invoice_created", agent="payment", appointment_id=1, payload={}, created_at=NOW),
    ])
    await session.commit()

    data = await queries.agents(session, NOW)

    assert set(data) == set(queries.AGENTS)
    assert data["reception"]["numbers"] == {"messages": 1, "booked": 0}
    assert data["reminder"]["numbers"] == {"sent": 1, "unconfirmed": 1}
    assert data["reminder"]["last"]["type"] == "reminder_sent"
    assert data["waitlist"]["numbers"] == {"filled": 0, "waiting": 2, "offered": 1}
    assert data["payment"]["last"] is None  # bookkeeping only
    assert data["reviews"]["numbers"]["rating"] is None


async def test_chats_keep_the_latest_messages_of_each_patient(session, monkeypatch):
    monkeypatch.setattr(queries, "CHAT_MESSAGES", 2)
    for i, (pid, role, text) in enumerate([
        (1, "user", "one"), (1, "assistant", "two"), (2, "user", "hi"), (1, "tool", "internal"), (1, "user", "three"),
    ]):
        session.add(Conversation(id=i + 1, patient_id=pid, role=role, content=text))
    await session.commit()

    assert [(m["patient"], m["text"]) for m in await queries.chats(session)] == [
        ("أحمد", "two"), ("نورة", "hi"), ("أحمد", "three"),
    ]
    assert [m["text"] for m in await queries.chat_after(session, 3)] == ["three"]
    assert await queries.latest_chat_id(session) == 5
