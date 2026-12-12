"""Operazioni su database: import pratica, import bonifici, riepilogo.

Ogni funzione di import fa commit: un file = una transazione.
"""

import csv
import io
import json
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import domain
from app.database import Base
from app.models import (
    Installment,
    Participant,
    ParticipantService,
    Payment,
    PaymentAllocation,
    Practice,
    Service,
    User,
)
from app.schemas import (
    AllocationOut,
    InstallmentOut,
    MovementOut,
    ParticipantOut,
    PracticeDetailOut,
    PracticeIn,
    PracticeItemOut,
    ServiceOut,
)

CSV_COLUMNS = ("id_movimento", "data", "iban_virtuale", "importo", "causale")


# --- Import pratica -----------------------------------------------------------


@dataclass
class PracticeImportResult:
    practice_id: str
    created: bool


def import_practice(session: Session, payload: str | bytes | dict) -> PracticeImportResult:
    """Importa il JSON di una pratica. Se practice_id esiste già non modifica nulla.

    Solleva ValueError (o pydantic.ValidationError, sua sottoclasse) se i dati non sono validi.
    """
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8-sig")
    if isinstance(payload, str):
        payload = json.loads(payload.removeprefix("﻿"), parse_float=Decimal)
    data = PracticeIn.model_validate(payload)

    if session.scalar(select(Practice).where(Practice.practice_id == data.practice_id)):
        return PracticeImportResult(data.practice_id, created=False)

    iban = domain.normalize_iban(data.virtual_iban)
    if session.scalar(select(Practice).where(Practice.virtual_iban == iban)):
        raise ValueError(f"IBAN virtuale {iban} già assegnato a un'altra pratica")

    practice = Practice(
        practice_id=data.practice_id,
        virtual_iban=iban,
        destination=data.destination,
        start_date=data.turn.start_date,
        end_date=data.turn.end_date,
    )
    session.add(practice)
    session.flush()

    plan = sorted(data.installments, key=lambda i: i.number)
    services: dict[str, Service] = {}

    for person in data.participants:
        participant = Participant(
            participant_id=person.participant_id,
            first_name=person.first_name,
            last_name=person.last_name,
        )
        practice.participants.append(participant)

        for item in person.services:
            if item.code not in services:
                services[item.code] = Service(practice_pk=practice.id, code=item.code, name=item.name)
                session.add(services[item.code])
            participant.services.append(
                ParticipantService(service=services[item.code], amount_eur=item.amount_eur)
            )

        quota = domain.money_sum(item.amount_eur for item in person.services)
        amounts = domain.split_quota(quota, [step.percent for step in plan])
        participant.installments = [
            Installment(number=step.number, percent=step.percent, due_date=step.due_date, amount=amount)
            for step, amount in zip(plan, amounts)
        ]

    session.commit()
    return PracticeImportResult(data.practice_id, created=True)


# --- Import bonifici ----------------------------------------------------------


@dataclass
class SkippedRow:
    line: int
    movement_id: str
    reason: str


@dataclass
class CsvImportResult:
    imported: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    skipped: list[SkippedRow] = field(default_factory=list)


def import_payments_csv(session: Session, content: str | bytes) -> CsvImportResult:
    """Importa i bonifici. Le righe non riconosciute finiscono in `skipped`.

    Solleva ValueError solo se il file intero è illeggibile (codifica o intestazione).
    """
    if isinstance(content, bytes):
        content = content.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(content.removeprefix("﻿"), newline=""))

    missing = set(CSV_COLUMNS) - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"colonne mancanti nel CSV: {', '.join(sorted(missing))}")

    result = CsvImportResult()
    for row in reader:
        movement_id = (row["id_movimento"] or "").strip()
        try:
            if _import_row(session, row, movement_id):
                result.imported.append(movement_id)
            else:
                result.duplicates.append(movement_id)
        except ValueError as error:
            result.skipped.append(SkippedRow(reader.line_num, movement_id, str(error)))

    session.commit()
    return result


def _import_row(session: Session, row: dict, movement_id: str) -> bool:
    """False se il movimento è già importato. ValueError se la riga va scartata.

    Tutti i controlli stanno prima della prima scrittura.
    """
    if None in row or None in row.values():
        raise ValueError("numero di colonne errato")
    if not movement_id or len(movement_id) > 64:
        raise ValueError("id_movimento mancante o troppo lungo")
    if session.scalar(select(Payment.id).where(Payment.movement_id == movement_id)):
        return False

    amount = domain.parse_amount(row["importo"])
    try:
        paid_on = date.fromisoformat(row["data"].strip())
    except ValueError:
        raise ValueError(f"data non valida: {row['data']!r}") from None

    iban = domain.normalize_iban(row["iban_virtuale"])
    practice = session.scalar(select(Practice).where(Practice.virtual_iban == iban))
    if practice is None:
        raise ValueError(f"IBAN virtuale sconosciuto: {iban}")

    causale = row["causale"].strip()
    matches = [
        p
        for p in practice.participants
        if domain.causale_matches(causale, practice.practice_id, p.first_name, p.last_name)
    ]
    if not matches:
        raise ValueError("causale senza codice pratica, nome e cognome di un partecipante")
    if len(matches) > 1:
        raise ValueError("causale ambigua: corrisponde a più partecipanti")

    _register_payment(
        session,
        Payment(
            movement_id=movement_id,
            practice_pk=practice.id,
            participant_pk=matches[0].id,
            paid_on=paid_on,
            amount=amount,
            description=causale,
        ),
    )
    return True


def _register_payment(session: Session, payment: Payment) -> None:
    """Salva il bonifico e lo imputa alle rate ancora aperte del partecipante."""
    # Su PostgreSQL blocca il partecipante, così due import paralleli non coprono la stessa rata.
    session.get(Participant, payment.participant_pk, with_for_update=True)

    installments = session.scalars(
        select(Installment).where(Installment.participant_pk == payment.participant_pk)
    ).all()
    open_installments = [
        domain.OpenInstallment(i.id, i.number, i.due_date, i.amount - _allocated(session, i.id))
        for i in installments
    ]
    payment.allocations = [
        PaymentAllocation(installment_pk=installment_pk, allocated_amount=part)
        for installment_pk, part in domain.allocate(payment.amount, open_installments)
    ]
    session.add(payment)
    session.flush()


def _allocated(session: Session, installment_pk: int) -> Decimal:
    # La somma si fa in Python: SUM() su SQLite passerebbe dai float.
    return domain.money_sum(
        session.scalars(
            select(PaymentAllocation.allocated_amount).where(
                PaymentAllocation.installment_pk == installment_pk
            )
        )
    )


# --- Riepilogo ----------------------------------------------------------------


def get_practice_summary(session: Session, practice_id: str) -> domain.PracticeSummary:
    practice = session.scalar(select(Practice).where(Practice.practice_id == practice_id))
    if practice is None:
        raise LookupError(f"pratica {practice_id} non trovata")

    participants = [_participant_summary(session, p) for p in practice.participants]
    return domain.PracticeSummary(
        practice_id=practice.practice_id,
        quota=domain.money_sum(p.quota for p in participants),
        paid=domain.money_sum(p.paid for p in participants),
        installments=domain.sum_installments([i for p in participants for i in p.installments]),
        participants=participants,
    )


def _participant_summary(session: Session, participant: Participant) -> domain.ParticipantSummary:
    return domain.ParticipantSummary(
        participant_id=participant.participant_id,
        first_name=participant.first_name,
        last_name=participant.last_name,
        quota=domain.money_sum(s.amount_eur for s in participant.services),
        paid=domain.money_sum(
            session.scalars(select(Payment.amount).where(Payment.participant_pk == participant.id))
        ),
        installments=[
            domain.InstallmentSummary(i.number, i.due_date, i.amount, _allocated(session, i.id))
            for i in participant.installments
        ],
    )


# --- Viste per l'API ----------------------------------------------------------


def list_practices(session: Session) -> list[PracticeItemOut]:
    practices = session.scalars(select(Practice).order_by(Practice.practice_id)).all()
    return [
        PracticeItemOut(
            **_header(practice, get_practice_summary(session, practice.practice_id)),
            participant_count=len(practice.participants),
        )
        for practice in practices
    ]


def get_practice_detail(session: Session, practice_id: str) -> PracticeDetailOut:
    """Vista completa di una pratica. LookupError se non esiste."""
    summary = get_practice_summary(session, practice_id)
    practice = session.scalar(select(Practice).where(Practice.practice_id == practice_id))

    participants = [
        ParticipantOut(
            participant_id=totals.participant_id,
            first_name=totals.first_name,
            last_name=totals.last_name,
            quota=totals.quota,
            paid=totals.paid,
            residual=totals.residual,
            unallocated=totals.unallocated,
            services=[
                ServiceOut(code=s.service.code, name=s.service.name, amount_eur=s.amount_eur)
                for s in sorted(participant.services, key=lambda s: s.service_pk)
            ],
            installments=[InstallmentOut.model_validate(i) for i in totals.installments],
        )
        for participant, totals in zip(practice.participants, summary.participants)
    ]

    return PracticeDetailOut(
        **_header(practice, summary),
        installments=[InstallmentOut.model_validate(i) for i in summary.installments],
        residual_rates_2_3=domain.money_sum(i.residual for i in summary.installments if i.number > 1),
        participants=participants,
        movements=_movements(session, practice),
    )


def _header(practice: Practice, summary: domain.PracticeSummary) -> dict:
    return {
        "practice_id": practice.practice_id,
        "destination": practice.destination,
        "start_date": practice.start_date,
        "end_date": practice.end_date,
        "virtual_iban": practice.virtual_iban,
        "quota": summary.quota,
        "paid": summary.paid,
        "residual": summary.residual,
        "unallocated": summary.unallocated,
    }


def _movements(session: Session, practice: Practice) -> list[MovementOut]:
    people = {p.id: p for p in practice.participants}
    numbers = {i.id: i.number for p in practice.participants for i in p.installments}
    payments = session.scalars(
        select(Payment)
        .where(Payment.practice_pk == practice.id)
        .order_by(Payment.paid_on, Payment.id)
    )

    movements = []
    for payment in payments:
        person = people[payment.participant_pk]
        allocations = sorted(payment.allocations, key=lambda a: numbers[a.installment_pk])
        movements.append(
            MovementOut(
                movement_id=payment.movement_id,
                paid_on=payment.paid_on,
                participant_id=person.participant_id,
                participant_name=f"{person.first_name} {person.last_name}",
                amount=payment.amount,
                unallocated=payment.amount - domain.money_sum(a.allocated_amount for a in allocations),
                description=payment.description,
                allocations=[
                    AllocationOut(
                        installment_number=numbers[a.installment_pk], amount=a.allocated_amount
                    )
                    for a in allocations
                ],
            )
        )
    return movements


# --- Reset demo ---------------------------------------------------------------


def reset_data(session: Session) -> None:
    """Svuota le tabelle delle pratiche e dei bonifici (non tocca gli utenti)."""
    for table in reversed(Base.metadata.sorted_tables):
        if table is not User.__table__:
            session.execute(table.delete())
    session.commit()
