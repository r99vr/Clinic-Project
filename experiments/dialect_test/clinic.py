"""Fake dental clinic used by the dialect test.

Everything here is in memory and deterministic, so every model sees exactly
the same clinic. Tool names and system prompt are in English (see the plan:
"system prompt وأسماء الأدوات بالإنجليزي، والرد بالعربي").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Literal

from pydantic_ai import Agent, RunContext

# "Now" for the test: Monday 21 Dec 2026, 18:00 Riyadh time.
NOW = datetime(2026, 12, 21, 18, 0)

AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]

SERVICES = {
    "checkup": {"name_ar": "كشف", "minutes": 20, "price_sar": 100, "doctors": ["D1", "D2"]},
    "emergency": {"name_ar": "كشف طارئ (ألم أو تورم)", "minutes": 30, "price_sar": 150, "doctors": ["D1", "D2"]},
    "cleaning": {"name_ar": "تنظيف وتلميع", "minutes": 30, "price_sar": 200, "doctors": ["D1"]},
    "filling": {"name_ar": "حشوة تجميلية", "minutes": 45, "price_sar": 350, "doctors": ["D2"]},
    "root_canal": {"name_ar": "علاج عصب", "minutes": 60, "price_sar": 1100, "doctors": ["D2"]},
    "extraction": {"name_ar": "خلع", "minutes": 30, "price_sar": 250, "doctors": ["D2"]},
    "whitening": {"name_ar": "تبييض", "minutes": 60, "price_sar": 1200, "doctors": ["D1"]},
    "braces_consult": {"name_ar": "استشارة تقويم", "minutes": 30, "price_sar": 150, "doctors": ["D3"]},
}

DOCTORS = {
    "D1": {"name_ar": "د. سارة العتيبي", "gender": "female", "specialty": "طب أسنان عام وتجميل"},
    "D2": {"name_ar": "د. خالد القحطاني", "gender": "male", "specialty": "علاج الجذور والحشوات"},
    "D3": {"name_ar": "د. فهد الشهري", "gender": "male", "specialty": "تقويم الأسنان"},
}

CLINIC_INFO = {
    "name_ar": "عيادة ابتسامة الشرقية لطب الأسنان",
    "address_ar": "الدمام، حي الشاطئ، شارع الأمير محمد بن فهد، مجمع الواحة الطبي، الدور الأول",
    "google_maps": "https://maps.google.com/?q=26.4207,50.0888",
    "phone": "013-800-1234",
    "hours_ar": "الأحد إلى الخميس: ٩ الصبح إلى ١ الظهر، و٤ العصر إلى ٩ الليل. السبت: ٤ العصر إلى ٩ الليل. الجمعة: مغلق.",
    "insurance_ar": "نقبل بوبا والتعاونية وميدغلف للكشف والحشوات والعصب والخلع. التبييض والتقويم تجميلي وما يغطيه التأمين.",
    "parking_ar": "مواقف مجانية تحت المجمع.",
}

# Fixed bookings by other patients, so some slots are taken: (date, "HH:MM", doctor)
TAKEN = {
    (date(2026, 12, 22), "16:00", "D1"),
    (date(2026, 12, 22), "17:30", "D1"),
    (date(2026, 12, 22), "16:00", "D2"),
    (date(2026, 12, 24), "09:00", "D2"),
    (date(2026, 12, 24), "10:30", "D2"),
    (date(2026, 12, 23), "17:00", "D1"),  # the test patient's own appointment A-101
}

Period = Literal["morning", "afternoon", "evening", "any"]
PERIODS = {
    "morning": (time(9, 0), time(13, 0)),
    "afternoon": (time(15, 0), time(18, 0)),
    "evening": (time(18, 0), time(21, 0)),
    "any": (time(0, 0), time(23, 59)),
}


def opening_blocks(d: date) -> list[tuple[time, time]]:
    wd = d.weekday()  # Mon=0 .. Sun=6
    if wd == 4:  # Friday
        return []
    if wd == 5:  # Saturday
        return [(time(16, 0), time(21, 0))]
    return [(time(9, 0), time(13, 0)), (time(16, 0), time(21, 0))]


def slot_id(d: date, hhmm: str, doctor: str) -> str:
    return f"S-{d:%Y%m%d}-{hhmm.replace(':', '')}-{doctor}"


def parse_slot(sid: str) -> tuple[date, str, str]:
    _, ymd, hm, doc = sid.split("-")
    return datetime.strptime(ymd, "%Y%m%d").date(), f"{hm[:2]}:{hm[2:]}", doc


@dataclass
class Clinic:
    """Per-run state. A fresh Clinic is created for every test case."""

    patient_name: str = "عبدالله"
    taken: set = field(default_factory=lambda: set(TAKEN))
    appointments: dict = field(
        default_factory=lambda: {
            "A-101": {
                "slot_id": slot_id(date(2026, 12, 23), "17:00", "D1"),
                "service": "cleaning",
                "status": "booked",
            }
        }
    )
    next_id: int = 102

    def free_slots(self, d: date, service: str, period: Period, doctor_id: str | None) -> list[dict]:
        doctors = SERVICES[service]["doctors"]
        if doctor_id:
            doctors = [x for x in doctors if x == doctor_id]
        lo, hi = PERIODS[period]
        out = []
        for start, end in opening_blocks(d):
            t = datetime.combine(d, start)
            while t.time() < end:
                hhmm = t.strftime("%H:%M")
                if lo <= t.time() < hi and t > NOW:
                    for doc in doctors:
                        if (d, hhmm, doc) not in self.taken:
                            out.append(
                                {
                                    "slot_id": slot_id(d, hhmm, doc),
                                    "date": d.isoformat(),
                                    "day_ar": AR_DAYS[d.weekday()],
                                    "time": hhmm,
                                    "doctor": DOCTORS[doc]["name_ar"],
                                }
                            )
                t += timedelta(minutes=30)
        return out


SYSTEM_PROMPT = f"""You are the reception agent of a dental clinic in Dammam, Saudi Arabia, chatting with patients on Telegram.

Rules:
- Always reply in Arabic, in a friendly Saudi (Gulf) dialect, short (1-4 sentences). Never reply in English.
- Use the tools for any fact about slots, prices, doctors, hours, location, insurance or the patient's appointments. Never invent them.
- Dates you pass to tools are YYYY-MM-DD. Periods: morning = 9:00-13:00, afternoon (العصر) = 15:00-18:00, evening (المغرب/الليل) = 18:00-21:00.
- To book: search slots first, then book only the slot the patient chose. If the patient names an exact free time, book it directly.
- To cancel or reschedule: look up the patient's appointments first. If they have only one upcoming appointment, act on it directly without asking which one.
- To reschedule to "the same time" on another day, search that day and move the appointment to the same time if it is free.
- Pain, swelling or bleeding: do not diagnose or recommend medicine. Offer the earliest emergency slot (service_code "emergency"), and tell them to go to the ER if swelling is severe or they have trouble breathing or swallowing.
- Anything unrelated to the clinic: decline politely in one sentence and offer help with appointments. Do not call tools for it.

Current date and time: {NOW:%Y-%m-%d %H:%M} ({AR_DAYS[NOW.weekday()]}), Asia/Riyadh.
Next days: """ + ", ".join(
    f"{AR_DAYS[(NOW + timedelta(days=i)).weekday()]} = {(NOW + timedelta(days=i)):%Y-%m-%d}" for i in range(0, 8)
)


def build_agent(model) -> Agent[Clinic, str]:
    agent = Agent(model, deps_type=Clinic, system_prompt=SYSTEM_PROMPT)

    @agent.tool_plain
    def list_services() -> list[dict]:
        """List clinic services with code, Arabic name, duration and price in SAR."""
        return [{"service_code": k, **{x: v[x] for x in ("name_ar", "minutes", "price_sar")}} for k, v in SERVICES.items()]

    @agent.tool_plain
    def list_doctors() -> list[dict]:
        """List doctors with id, name, gender and specialty."""
        return [{"doctor_id": k, **v} for k, v in DOCTORS.items()]

    @agent.tool_plain
    def get_clinic_info() -> dict:
        """Clinic name, address, map link, phone, opening hours, insurance and parking."""
        return CLINIC_INFO

    @agent.tool
    def find_available_slots(
        ctx: RunContext[Clinic],
        date: str,
        service_code: str,
        period: Period = "any",
        doctor_id: str | None = None,
    ) -> dict:
        """Find free appointment slots.

        Args:
            date: Day to search, YYYY-MM-DD.
            service_code: One of the codes from list_services, e.g. cleaning, filling, checkup, emergency.
            period: morning, afternoon, evening or any.
            doctor_id: Optional doctor id (D1, D2, D3) to only see that doctor.
        """
        if service_code not in SERVICES:
            return {"error": f"unknown service_code. valid: {list(SERVICES)}"}
        try:
            d = datetime.strptime(date, "%Y-%m-%d").date()
        except ValueError:
            return {"error": "date must be YYYY-MM-DD"}
        if not opening_blocks(d):
            return {"slots": [], "note": "العيادة مغلقة هذا اليوم"}
        return {"slots": ctx.deps.free_slots(d, service_code, period, doctor_id)}

    @agent.tool
    def book_appointment(ctx: RunContext[Clinic], slot_id: str, service_code: str) -> dict:
        """Book a free slot (slot_id from find_available_slots) for the current patient."""
        try:
            d, hhmm, doc = parse_slot(slot_id)
        except Exception:
            return {"error": "invalid slot_id"}
        if (d, hhmm, doc) in ctx.deps.taken or service_code not in SERVICES:
            return {"error": "slot not available"}
        ctx.deps.taken.add((d, hhmm, doc))
        aid = f"A-{ctx.deps.next_id}"
        ctx.deps.next_id += 1
        ctx.deps.appointments[aid] = {"slot_id": slot_id, "service": service_code, "status": "booked"}
        return {"appointment_id": aid, "date": d.isoformat(), "time": hhmm, "doctor": DOCTORS[doc]["name_ar"]}

    @agent.tool
    def get_my_appointments(ctx: RunContext[Clinic]) -> list[dict]:
        """List the current patient's upcoming appointments."""
        out = []
        for aid, a in ctx.deps.appointments.items():
            if a["status"] != "booked":
                continue
            d, hhmm, doc = parse_slot(a["slot_id"])
            out.append(
                {
                    "appointment_id": aid,
                    "date": d.isoformat(),
                    "day_ar": AR_DAYS[d.weekday()],
                    "time": hhmm,
                    "service": SERVICES[a["service"]]["name_ar"],
                    "service_code": a["service"],
                    "doctor": DOCTORS[doc]["name_ar"],
                }
            )
        return out

    @agent.tool
    def cancel_appointment(ctx: RunContext[Clinic], appointment_id: str) -> dict:
        """Cancel one of the current patient's appointments."""
        a = ctx.deps.appointments.get(appointment_id)
        if not a or a["status"] != "booked":
            return {"error": "appointment not found"}
        a["status"] = "cancelled"
        ctx.deps.taken.discard(parse_slot(a["slot_id"]))
        return {"ok": True}

    @agent.tool
    def reschedule_appointment(ctx: RunContext[Clinic], appointment_id: str, new_slot_id: str) -> dict:
        """Move one of the patient's appointments to a new free slot."""
        a = ctx.deps.appointments.get(appointment_id)
        if not a or a["status"] != "booked":
            return {"error": "appointment not found"}
        try:
            new = parse_slot(new_slot_id)
        except Exception:
            return {"error": "invalid new_slot_id"}
        if new in ctx.deps.taken:
            return {"error": "slot not available"}
        if new[2] not in SERVICES[a["service"]]["doctors"]:
            return {"error": "this doctor does not offer the service"}
        ctx.deps.taken.discard(parse_slot(a["slot_id"]))
        ctx.deps.taken.add(new)
        a["slot_id"] = new_slot_id
        return {"ok": True, "date": new[0].isoformat(), "time": new[1], "doctor": DOCTORS[new[2]]["name_ar"]}

    return agent
