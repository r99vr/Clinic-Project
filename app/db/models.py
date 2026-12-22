"""Database models for the smart dental clinic.

All timestamps are timezone-aware and stored in UTC. Doctor working hours
(`work_start`, `work_end`) are local clinic time (settings.clinic_timezone).
Weekday numbers follow Python: Monday=0 ... Sunday=6.
"""

from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Text,
    Time,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

APPOINTMENT_STATUSES = ("booked", "confirmed", "cancelled", "completed", "no_show")
WAITLIST_STATUSES = ("waiting", "offered", "booked", "expired", "removed")
PERIODS = ("morning", "afternoon", "evening")
PLAN_STATUSES = ("active", "completed", "cancelled")
INVOICE_STATUSES = ("pending", "paid", "failed", "cancelled")
CONVERSATION_ROLES = ("user", "assistant", "tool", "system")


def _in(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Patient(TimestampMixin, Base):
    __tablename__ = "patients"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    # False until the patient tells the bot their name; `name` is then only a placeholder.
    name_confirmed: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    phone: Mapped[str | None] = mapped_column(String(20), unique=True)
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    last_visit_at: Mapped[date | None] = mapped_column(Date)
    next_recall_date: Mapped[date | None] = mapped_column(Date, index=True)

    appointments: Mapped[list["Appointment"]] = relationship(back_populates="patient")


class Doctor(TimestampMixin, Base):
    __tablename__ = "doctors"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    specialty: Mapped[str] = mapped_column(String(120))
    # Weekday ints, Monday=0 ... Sunday=6.
    work_days: Mapped[list[int]] = mapped_column(JSONB, default=list)
    work_start: Mapped[time] = mapped_column(Time)
    work_end: Mapped[time] = mapped_column(Time)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    appointments: Mapped[list["Appointment"]] = relationship(back_populates="doctor")


class Service(TimestampMixin, Base):
    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint("duration_minutes > 0", name="duration_positive"),
        CheckConstraint("price_sar >= 0", name="price_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    price_sar: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    # Days until the patient should come back for this service (recall agent). Null = no recall.
    recall_days: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    # Doctors who can perform this service. Null = any active doctor.
    doctor_ids: Mapped[list[int] | None] = mapped_column(JSONB)


class Appointment(TimestampMixin, Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(_in("status", APPOINTMENT_STATUSES), name="status_valid"),
        CheckConstraint("ends_at > starts_at", name="ends_after_starts"),
        # A doctor cannot have two active appointments starting at the same time.
        Index(
            "uq_appointments_doctor_active_slot",
            "doctor_id",
            "starts_at",
            unique=True,
            postgresql_where=text("status IN ('booked', 'confirmed')"),
        ),
        Index("ix_appointments_starts_at", "starts_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"), index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20), server_default="booked")
    # Where the booking came from: telegram / dashboard / waitlist / recall / plan_followup.
    source: Mapped[str] = mapped_column(String(20), server_default="telegram")
    notes: Mapped[str | None] = mapped_column(Text)
    reminder_24h_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_2h_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    patient: Mapped[Patient] = relationship(back_populates="appointments")
    doctor: Mapped[Doctor] = relationship(back_populates="appointments")
    service: Mapped[Service] = relationship()


class Waitlist(TimestampMixin, Base):
    __tablename__ = "waitlist"
    __table_args__ = (
        CheckConstraint(_in("status", WAITLIST_STATUSES), name="status_valid"),
        CheckConstraint(
            "preferred_period IS NULL OR " + _in("preferred_period", PERIODS), name="period_valid"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id"))  # null = any doctor
    preferred_days: Mapped[list[int] | None] = mapped_column(JSONB)  # weekday ints, Mon=0; null = any
    preferred_period: Mapped[str | None] = mapped_column(String(20))  # morning / afternoon / evening
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), server_default="waiting")
    offered_appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))
    offered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TreatmentPlan(TimestampMixin, Base):
    __tablename__ = "treatment_plans"
    __table_args__ = (CheckConstraint(_in("status", PLAN_STATUSES), name="status_valid"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id"))
    title: Mapped[str] = mapped_column(String(200))
    # [{"service_id": 4, "note": "...", "done": false}, ...]
    remaining_steps: Mapped[list[dict]] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(20), server_default="active")
    last_followup_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Invoice(TimestampMixin, Base):
    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint(_in("status", INVOICE_STATUSES), name="status_valid"),
        CheckConstraint("amount_sar >= 0", name="amount_non_negative"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    appointment_id: Mapped[int] = mapped_column(
        ForeignKey("appointments.id", ondelete="CASCADE"), unique=True
    )
    amount_sar: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    moyasar_payment_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    payment_url: Mapped[str | None] = mapped_column(Text)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Review(TimestampMixin, Base):
    __tablename__ = "reviews"
    __table_args__ = (CheckConstraint("rating BETWEEN 1 AND 5", name="rating_range"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    appointment_id: Mapped[int] = mapped_column(
        ForeignKey("appointments.id", ondelete="CASCADE"), unique=True
    )
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id", ondelete="CASCADE"), index=True)
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(50))  # AI-classified topic, e.g. "wait_time"
    google_link_sent: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    manager_notified: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))


class Event(Base):
    """The event bus: every agent writes what it did here, others read from it,
    and the dashboard streams it over SSE."""

    __tablename__ = "events"
    __table_args__ = (Index("ix_events_type_created_at", "type", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    type: Mapped[str] = mapped_column(String(50))  # e.g. appointment.booked
    agent: Mapped[str] = mapped_column(String(30))  # e.g. reception
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients.id", ondelete="SET NULL"))
    appointment_id: Mapped[int | None] = mapped_column(
        ForeignKey("appointments.id", ondelete="SET NULL")
    )
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class Conversation(TimestampMixin, Base):
    """Chat history so the reception agent remembers each patient's context."""

    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint(_in("role", CONVERSATION_ROLES), name="role_valid"),
        Index("ix_conversations_chat_created", "telegram_chat_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    patient_id: Mapped[int | None] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"), index=True
    )
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    # Raw Pydantic AI message (tool calls etc.), optional.
    message_json: Mapped[dict | None] = mapped_column(JSONB)
