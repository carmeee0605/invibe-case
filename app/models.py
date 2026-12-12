"""Modelli ORM. Specchio di db/schema.sql."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

Money = Numeric(12, 2)


class User(Base):
    """Predisposizione per la futura area riservata: nessun login per ora."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Practice(Base):
    __tablename__ = "practices"

    id: Mapped[int] = mapped_column(primary_key=True)
    practice_id: Mapped[str] = mapped_column(String(50), unique=True)
    virtual_iban: Mapped[str] = mapped_column(String(50), unique=True)
    destination: Mapped[str] = mapped_column(String(200))
    start_date: Mapped[date]
    end_date: Mapped[date]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    participants: Mapped[list["Participant"]] = relationship(order_by="Participant.id")


class Participant(Base):
    __tablename__ = "participants"
    __table_args__ = (UniqueConstraint("practice_pk", "participant_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    practice_pk: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    user_pk: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    participant_id: Mapped[str] = mapped_column(String(50))
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))

    services: Mapped[list["ParticipantService"]] = relationship()
    installments: Mapped[list["Installment"]] = relationship(
        order_by="Installment.due_date, Installment.number"
    )
    payments: Mapped[list["Payment"]] = relationship()


class Service(Base):
    __tablename__ = "services"
    __table_args__ = (UniqueConstraint("practice_pk", "code"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    practice_pk: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    code: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(200))


class ParticipantService(Base):
    __tablename__ = "participant_services"
    __table_args__ = (CheckConstraint("amount_eur >= 0"),)

    participant_pk: Mapped[int] = mapped_column(ForeignKey("participants.id"), primary_key=True)
    service_pk: Mapped[int] = mapped_column(ForeignKey("services.id"), primary_key=True)
    amount_eur: Mapped[Decimal] = mapped_column(Money)  # congelato alla prenotazione

    service: Mapped[Service] = relationship()


class Installment(Base):
    __tablename__ = "installments"
    __table_args__ = (
        UniqueConstraint("participant_pk", "number"),
        CheckConstraint("amount >= 0"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    participant_pk: Mapped[int] = mapped_column(ForeignKey("participants.id"))
    number: Mapped[int]
    percent: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    due_date: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Money)

    allocations: Mapped[list["PaymentAllocation"]] = relationship()


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (CheckConstraint("amount > 0"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    movement_id: Mapped[str] = mapped_column(String(64), unique=True)
    practice_pk: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    participant_pk: Mapped[int] = mapped_column(ForeignKey("participants.id"))
    paid_on: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Money)
    description: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    allocations: Mapped[list["PaymentAllocation"]] = relationship()


class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"
    __table_args__ = (CheckConstraint("allocated_amount > 0"),)

    payment_pk: Mapped[int] = mapped_column(ForeignKey("payments.id"), primary_key=True)
    installment_pk: Mapped[int] = mapped_column(ForeignKey("installments.id"), primary_key=True)
    allocated_amount: Mapped[Decimal] = mapped_column(Money)
