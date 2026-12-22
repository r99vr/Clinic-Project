"""Drive the reception agent with a scripted model (no API key needed)."""

import json

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlalchemy import func, select

from app.agents.reception.chat import FALLBACK_REPLY, handle_message
from app.db.models import Appointment, Conversation, Event, Patient
from app.services.booking import UNNAMED_PATIENT
from tests.conftest import NOW


def _last_tool_return(messages: list[ModelMessage]) -> ToolReturnPart | None:
    for part in messages[-1].parts:
        if isinstance(part, ToolReturnPart):
            return part
    return None


def booking_script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    tool_names = {t.name for t in info.function_tools}
    assert {"find_free_slots", "book_appointment", "cancel_appointment", "reschedule_appointment",
            "my_appointments", "clinic_faq", "join_waitlist", "list_services"} <= tool_names
    ret = _last_tool_return(messages)
    if ret is None:
        return ModelResponse(parts=[ToolCallPart("find_free_slots", {
            "service_id": 1, "date_from": "2026-12-22", "part_of_day": "afternoon"})])
    if ret.tool_name == "find_free_slots":
        slot = ret.content["slots"][0]
        return ModelResponse(parts=[ToolCallPart("book_appointment", {
            "service_id": 1, "doctor_id": slot["doctor_id"], "starts_at": slot["starts_at"]})])
    assert ret.tool_name == "book_appointment" and ret.content["ok"], ret.content
    return ModelResponse(parts=[TextPart("تم حجز موعدك بكرة الثلاثاء ٤ العصر ✅")])


async def test_booking_turn_writes_appointment_history_and_events(session_factory):
    reply = await handle_message(
        telegram_chat_id=111, text="أبي موعد تنظيف بكرة العصر",
        session_factory=session_factory, model=FunctionModel(booking_script), now=lambda: NOW,
    )
    assert "تم حجز" in reply
    async with session_factory() as s:
        appt = await s.scalar(select(Appointment))
        assert appt.patient_id == 1 and appt.status == "booked"
        assert appt.starts_at.isoformat().startswith("2026-12-22T13:00")  # 16:00 Riyadh
        assert await s.scalar(select(func.count()).select_from(Event).where(Event.type == "appointment_booked")) == 1
        roles = (await s.scalars(select(Conversation.role).order_by(Conversation.id))).all()
        assert roles == ["user", "assistant"]


async def test_history_is_sent_on_next_turn(session_factory):
    seen: list[int] = []

    def echo(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.append(len(messages))
        return ModelResponse(parts=[TextPart("هلا")])

    for _ in range(2):
        await handle_message(telegram_chat_id=222, text="هلا",
                             session_factory=session_factory, model=FunctionModel(echo), now=lambda: NOW)
    assert seen == [1, 3]  # second run sees request+response of the first


async def test_instructions_carry_current_date(session_factory):
    captured = {}

    def grab(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        captured["instructions"] = info.instructions
        return ModelResponse(parts=[TextPart("تمام")])

    await handle_message(telegram_chat_id=111, text="بكرة فاضي؟",
                         session_factory=session_factory, model=FunctionModel(grab), now=lambda: NOW)
    text = captured["instructions"]
    assert "Monday 2026-12-21 12:00" in text and "Tomorrow is Tuesday 2026-12-22" in text


async def test_new_telegram_user_is_registered(session_factory):
    await handle_message(telegram_chat_id=555, text="السلام عليكم",
                         session_factory=session_factory,
                         model=FunctionModel(lambda m, i: ModelResponse(parts=[TextPart("وعليكم السلام")])),
                         now=lambda: NOW)
    async with session_factory() as s:
        ev = await s.scalar(select(Event).where(Event.type == "patient_registered"))
        assert not ev.payload
        patient = await s.get(Patient, ev.patient_id)
        assert (patient.name, patient.name_confirmed) == (UNNAMED_PATIENT, False)


async def test_model_failure_returns_fallback(session_factory):
    def boom(messages, info):
        raise RuntimeError("api down")

    reply = await handle_message(telegram_chat_id=111, text="هلا",
                                 session_factory=session_factory, model=FunctionModel(boom), now=lambda: NOW)
    assert reply == FALLBACK_REPLY


async def test_tool_errors_are_returned_not_raised(session_factory):
    calls = []

    def script(messages, info):
        ret = _last_tool_return(messages)
        if ret is None:
            return ModelResponse(parts=[ToolCallPart("book_appointment", {
                "service_id": 1, "doctor_id": 1, "starts_at": "2026-12-25T17:00:00+03:00"})])  # Friday
        calls.append(ret.content)
        return ModelResponse(parts=[TextPart("الجمعة إجازة")])

    await handle_message(telegram_chat_id=111, text="الجمعة ٥",
                         session_factory=session_factory, model=FunctionModel(script), now=lambda: NOW)
    assert calls == [{"ok": False, "error": "outside_working_hours", "detail": "Doctor does not work at that time"}]


async def test_list_services_gives_doctor_names(session_factory):
    seen = {}

    def script(messages, info):
        ret = _last_tool_return(messages)
        if ret is None:
            return ModelResponse(parts=[ToolCallPart("list_services", {})])
        seen["services"] = ret.content
        return ModelResponse(parts=[TextPart("تمام")])

    await handle_message(telegram_chat_id=111, text="كم الأسعار؟",
                         session_factory=session_factory, model=FunctionModel(script), now=lambda: NOW)
    by_name = {s["name"]: s["doctors"] for s in seen["services"]}
    assert by_name["متابعة تقويم"] == ["د. خالد"]
    assert by_name["تنظيف"] == ["د. سارة", "د. خالد"]  # no doctor_ids = every active doctor


async def test_booking_waits_until_the_patient_gives_a_name(session_factory):
    seen, instructions = [], []

    def script(messages, info):
        instructions.append(info.instructions)
        book = ToolCallPart("book_appointment", {
            "service_id": 1, "doctor_id": 1, "starts_at": "2026-12-22T17:00:00+03:00"})
        ret = _last_tool_return(messages)
        if ret is None:
            return ModelResponse(parts=[book])
        seen.append((ret.tool_name, ret.content.get("error")))
        if ret.content.get("error") == "name_required":
            return ModelResponse(parts=[ToolCallPart("update_my_details", {"name": " محمد  العتيبي "})])
        if ret.tool_name == "update_my_details":
            return ModelResponse(parts=[book])
        return ModelResponse(parts=[TextPart("تم")])

    await handle_message(telegram_chat_id=555, text="احجز لي", session_factory=session_factory,
                         model=FunctionModel(script), now=lambda: NOW)
    assert seen == [("book_appointment", "name_required"), ("update_my_details", None), ("book_appointment", None)]
    assert "NOT known yet" in instructions[0] and "on file: محمد العتيبي." in instructions[-1]
    async with session_factory() as s:
        patient = await s.scalar(select(Patient).where(Patient.telegram_chat_id == 555))
        assert (patient.name, patient.name_confirmed) == ("محمد العتيبي", True)


async def test_waitlist_needs_a_name_and_a_blank_name_is_refused(session_factory):
    seen = []

    def script(messages, info):
        ret = _last_tool_return(messages)
        if ret is None:
            return ModelResponse(parts=[ToolCallPart("update_my_details", {"name": " . "})])
        seen.append(ret.content["error"])
        if ret.tool_name == "update_my_details":
            return ModelResponse(parts=[ToolCallPart("join_waitlist", {"service_id": 1})])
        return ModelResponse(parts=[TextPart("وش اسمك؟")])

    await handle_message(telegram_chat_id=555, text="حطني بالانتظار", session_factory=session_factory,
                         model=FunctionModel(script), now=lambda: NOW)
    assert seen == ["invalid_name", "name_required"]
