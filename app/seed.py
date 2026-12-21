"""Fill the database with fake demo data for a dental clinic.

Usage:
    python -m app.seed           # only if the database is empty
    python -m app.seed --reset   # wipe all tables first (demo reset)

Everything is fake. Dates are generated relative to today, so the demo always
has a fresh mix of past visits, upcoming appointments and recalls that are due.
The output is deterministic for a given day (fixed random seed).

GUESSES (to confirm with the clinic / adjust freely):
  * Prices in SAR and durations are rough Saudi market estimates.
  * Working hours 16:00-22:00, Sunday-Thursday; Dr. Noura also works Saturday.
  * Recall intervals: cleaning every 6 months, orthodontic follow-up monthly.
"""

import argparse
import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    Appointment,
    Base,
    Doctor,
    Event,
    Invoice,
    Patient,
    Review,
    Service,
    TreatmentPlan,
    Waitlist,
)

TZ = ZoneInfo(settings.clinic_timezone)
MON, TUE, WED, THU, FRI, SAT, SUN = range(7)

DOCTORS = [
    # name, specialty, work_days
    ("د. نورة الشهري", "طب أسنان عام وتجميل", [SUN, MON, TUE, WED, THU, SAT]),
    ("د. فهد العتيبي", "علاج العصب والجراحة", [SUN, MON, TUE, WED, THU]),
    ("د. سارة القحطاني", "تقويم الأسنان", [SUN, TUE, THU]),
]

# name, minutes, price SAR, recall days, which doctors (index in DOCTORS) can do it
SERVICES = [
    ("كشف واستشارة", 30, 100, None, [0, 1, 2]),
    ("تنظيف وتلميع", 45, 250, 180, [0]),
    ("حشوة تجميلية", 45, 350, None, [0, 1]),
    ("علاج عصب", 90, 1200, None, [1]),
    ("خلع عادي", 30, 200, None, [0, 1]),
    ("خلع ضرس عقل جراحي", 60, 900, None, [1]),
    ("تبييض الأسنان", 60, 1500, 365, [0]),
    ("تاج زيركون", 60, 1800, None, [0, 1]),
    ("متابعة تقويم شهرية", 30, 300, 30, [2]),
    ("أشعة بانوراما", 15, 150, None, [0, 1, 2]),
]

MALE_NAMES = ["محمد", "عبدالله", "خالد", "فيصل", "سعود", "تركي", "ناصر", "عبدالعزيز",
              "سلطان", "ماجد", "بندر", "يوسف", "عمر", "راكان", "مشعل", "نواف"]
FEMALE_NAMES = ["نورة", "سارة", "ريم", "لمى", "هيفاء", "منيرة", "العنود", "دانة",
                "غادة", "جود", "رهف", "شهد", "أمل", "هند", "لطيفة", "وعد"]
FAMILY_NAMES = ["الدوسري", "الغامدي", "الزهراني", "العنزي", "الشمري", "الحربي", "المطيري",
                "السبيعي", "القحطاني", "العتيبي", "الشهري", "الرشيدي", "البقمي", "الجهني",
                "الأحمدي", "المالكي", "السهلي", "الخالدي"]

REVIEW_COMMENTS = {
    5: ["الدكتورة ممتازة وما حسيت بأي ألم", "تعامل راقي ومواعيد مضبوطة", "شكرًا على الاهتمام"],
    4: ["تجربة حلوة بس الانتظار كان شوي طويل", "ممتازين، الله يعطيكم العافية"],
    3: ["الشغل زين بس تأخروا علي نص ساعة"],
    2: ["السعر غالي مقارنة بغيركم", "ما شرحوا لي الخطة كويس"],
    1: ["انتظرت ساعة وما أحد اعتذر"],
}

N_PATIENTS = 50
PAST_DAYS = 60
FUTURE_DAYS = 14


def local_dt(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=TZ)


def fake_phone(rng: random.Random, used: set[str]) -> str:
    while True:
        phone = "05" + "".join(str(rng.randint(0, 9)) for _ in range(8))
        if phone not in used:
            used.add(phone)
            return phone


def seed(session: Session, today: date) -> dict[str, int]:
    rng = random.Random(42)
    now = datetime.now(TZ)

    doctors = [
        Doctor(name=n, specialty=s, work_days=days, work_start=time(16, 0), work_end=time(22, 0))
        for n, s, days in DOCTORS
    ]
    session.add_all(doctors)

    services = [
        Service(name=n, duration_minutes=m, price_sar=Decimal(p), recall_days=r)
        for n, m, p, r, _ in SERVICES
    ]
    session.add_all(services)
    session.flush()
    for service, (*_, d_indexes) in zip(services, SERVICES):
        service.doctor_ids = [doctors[i].id for i in d_indexes]

    phones: set[str] = set()
    patients = []
    for i in range(N_PATIENTS):
        first = rng.choice(MALE_NAMES if i % 2 == 0 else FEMALE_NAMES)
        patients.append(
            Patient(name=f"{first} {rng.choice(FAMILY_NAMES)}", phone=fake_phone(rng, phones))
        )
    session.add_all(patients)
    session.flush()

    # The last 10 patients have no recent visits: recall and "new patient" material.
    active_patients, dormant_patients = patients[:-10], patients[-10:]

    doctor_services = {
        d_idx: [services[s_idx] for s_idx, sv in enumerate(SERVICES) if d_idx in sv[4]]
        for d_idx in range(len(doctors))
    }

    # --- Appointments: walk each doctor's working days and fill slots ---
    appointments: list[Appointment] = []
    events: list[Event] = []
    for offset in range(-PAST_DAYS, FUTURE_DAYS + 1):
        day = today + timedelta(days=offset)
        for d_idx, doctor in enumerate(doctors):
            if day.weekday() not in doctor.work_days:
                continue
            # Keep plenty of free slots so the live demo can book.
            fill = 0.2 if offset < 0 else (0.4 if offset <= 2 else 0.2)
            cursor = local_dt(day, doctor.work_start)
            end_of_day = local_dt(day, doctor.work_end)
            while cursor < end_of_day:
                service = rng.choice(doctor_services[d_idx])
                ends = cursor + timedelta(minutes=service.duration_minutes)
                if ends > end_of_day or rng.random() > fill:
                    cursor += timedelta(minutes=30)
                    continue
                patient = rng.choice(active_patients)
                if ends <= now:
                    status = rng.choices(
                        ["completed", "no_show", "cancelled"], weights=[85, 8, 7]
                    )[0]
                elif cursor <= now + timedelta(hours=48):
                    status = rng.choice(["booked", "confirmed"])
                else:
                    status = rng.choices(["booked", "confirmed", "cancelled"], weights=[75, 20, 5])[0]
                appt = Appointment(
                    patient=patient, doctor=doctor, service=service,
                    starts_at=cursor, ends_at=ends, status=status,
                    source=rng.choice(["telegram", "telegram", "dashboard"]),
                    created_at=cursor - timedelta(days=rng.randint(1, 10)),
                )
                appointments.append(appt)
                # keep slots on a 15-minute grid
                step = -(-service.duration_minutes // 15) * 15
                cursor += timedelta(minutes=step)
    session.add_all(appointments)
    session.flush()

    # Some recent bookings came from the agents, so the dashboard's "recovered" panel
    # has history. Separate RNG so the rest of the data stays the same.
    agent_rng = random.Random(7)
    for appt in appointments:
        # Upcoming bookings were made in the past, never "later today".
        if appt.created_at > now:
            appt.created_at = now - timedelta(minutes=agent_rng.randint(20, 60 * 48))
        if appt.status == "cancelled" or appt.created_at < now - timedelta(days=30):
            continue
        roll = agent_rng.random()
        if roll < 0.06:
            appt.source = "waitlist"
        elif roll < 0.12 and appt.service.recall_days:
            appt.source = "recall"

    # --- Invoices and reviews for completed visits ---
    invoices, reviews = [], []
    for appt in appointments:
        if appt.status != "completed":
            continue
        recent = appt.ends_at > now - timedelta(days=3)
        paid = not recent or rng.random() < 0.5  # a few unpaid recent ones for the payment agent
        inv = Invoice(
            appointment_id=appt.id,
            amount_sar=appt.service.price_sar,
            status="paid" if paid else "pending",
            moyasar_payment_id=f"test_seed_{appt.id:05d}" if paid else None,
            paid_at=min(appt.ends_at + timedelta(minutes=rng.randint(5, 240)), now) if paid else None,
            created_at=appt.ends_at,
        )
        invoices.append(inv)
        if paid and rng.random() < 0.35:
            rating = rng.choices([5, 4, 3, 2, 1], weights=[50, 25, 10, 10, 5])[0]
            reviews.append(Review(
                appointment_id=appt.id, patient_id=appt.patient_id, rating=rating,
                comment=rng.choice(REVIEW_COMMENTS[rating]),
                google_link_sent=rating >= 4, manager_notified=rating <= 3,
                created_at=inv.paid_at + timedelta(hours=1),
            ))
    session.add_all(invoices + reviews)

    # --- Patient visit history and recall dates ---
    last_visit: dict[int, Appointment] = {}
    for appt in appointments:
        if appt.status == "completed":
            prev = last_visit.get(appt.patient_id)
            if prev is None or appt.starts_at > prev.starts_at:
                last_visit[appt.patient_id] = appt
    for patient in patients:
        appt = last_visit.get(patient.id)
        if appt is None:
            continue
        patient.last_visit_at = appt.starts_at.astimezone(TZ).date()
        if appt.service.recall_days:
            patient.next_recall_date = patient.last_visit_at + timedelta(days=appt.service.recall_days)
    # Make sure the recall agent has work today: older cleanings that are due now.
    cleaning = services[1]
    for patient in dormant_patients[:6]:
        patient.last_visit_at = today - timedelta(days=cleaning.recall_days + rng.randint(0, 20))
        patient.next_recall_date = patient.last_visit_at + timedelta(days=cleaning.recall_days)

    # --- Treatment plans with steps that are not booked yet ---
    plan_templates = [
        (1, "علاج عصب ثم تاج", [3, 7]),
        (0, "حشوات متعددة", [2, 2]),
        (1, "خلع ضرس العقل", [9, 5]),
        (0, "تنظيف ثم تبييض", [1, 6]),
        (2, "بداية تقويم", [9, 8]),
        (1, "علاج عصب ضرس سفلي", [3]),
    ]
    plans = []
    for patient, (d_idx, title, steps) in zip(rng.sample(patients, len(plan_templates)), plan_templates):
        plans.append(TreatmentPlan(
            patient_id=patient.id, doctor_id=doctors[d_idx].id, title=title,
            remaining_steps=[
                {"service_id": services[s].id, "service": services[s].name, "done": False}
                for s in steps
            ],
            last_followup_at=now - timedelta(days=rng.randint(8, 30)),
            created_at=now - timedelta(days=rng.randint(20, 45)),
        ))
    session.add_all(plans)

    # --- Waitlist ---
    waiting = []
    for pos, patient in enumerate(rng.sample(patients, 8), start=1):
        waiting.append(Waitlist(
            patient_id=patient.id,
            service_id=rng.choice([services[1].id, services[0].id, services[2].id]),
            preferred_days=rng.choice([None, [SUN, MON], [TUE, WED, THU]]),
            preferred_period=rng.choice([None, "afternoon", "evening"]),
            position=pos, status="waiting",
            created_at=now - timedelta(days=rng.randint(1, 10)),
        ))
    session.add_all(waiting)
    session.flush()

    # --- A recent activity log so the dashboard is not empty on first load ---
    recent = [a for a in appointments if a.created_at > now - timedelta(days=2)]
    for appt in recent[:15]:
        events.append(Event(
            type="appointment_booked", agent="reception",
            patient_id=appt.patient_id, appointment_id=appt.id,
            payload={"service": appt.service.name, "doctor": appt.doctor.name,
                     "starts_at": appt.starts_at.isoformat(), "seed": True},
            created_at=appt.created_at,
        ))
    patient_of = {a.id: a.patient_id for a in appointments}
    for inv in invoices:
        if inv.paid_at and inv.paid_at > now - timedelta(days=2):
            events.append(Event(
                type="invoice_paid", agent="payment", appointment_id=inv.appointment_id,
                patient_id=patient_of[inv.appointment_id],
                payload={"amount_sar": str(inv.amount_sar), "seed": True},
                created_at=inv.paid_at,
            ))
    for appt in appointments:
        if appt.source == "waitlist" and appt.created_at > now - timedelta(days=2):
            events.append(Event(
                type="waitlist_slot_filled", agent="waitlist",
                patient_id=appt.patient_id, appointment_id=appt.id,
                payload={"new_appointment_id": appt.id, "service_name": appt.service.name,
                         "doctor_name": appt.doctor.name,
                         "starts_at": appt.starts_at.astimezone(TZ).isoformat(timespec="minutes"),
                         "minutes_to_fill": agent_rng.randint(2, 14), "seed": True},
                created_at=appt.created_at,
            ))
    events.sort(key=lambda e: e.created_at)
    session.add_all(events)

    return {
        "doctors": len(doctors), "services": len(services), "patients": len(patients),
        "appointments": len(appointments), "invoices": len(invoices), "reviews": len(reviews),
        "treatment_plans": len(plans), "waitlist": len(waiting), "events": len(events),
    }


def reset(session: Session) -> None:
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reset", action="store_true", help="wipe all data first")
    args = parser.parse_args()

    engine = create_engine(settings.database_url)
    with Session(engine) as session, session.begin():
        if args.reset:
            reset(session)
        elif session.scalar(select(func.count()).select_from(Patient)):
            raise SystemExit("Database already has data. Use --reset to wipe and reseed.")
        counts = seed(session, datetime.now(TZ).date())
    for name, n in counts.items():
        print(f"{name:>16}: {n}")


if __name__ == "__main__":
    main()
