"""Dashboard queries and the "simulate day" runner."""

from datetime import datetime, timedelta, timezone

from app.dashboard import queries, simulate
from app.db.models import Appointment, Event, Invoice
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
