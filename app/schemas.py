"""Schemi Pydantic: validazione del JSON di una pratica e risposte dell'API."""

from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text50 = Annotated[str, Field(min_length=1, max_length=50)]
Text100 = Annotated[str, Field(min_length=1, max_length=100)]
Text200 = Annotated[str, Field(min_length=1, max_length=200)]


class _Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


def _require_unique(values: list, label: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"{label} duplicati")


class TurnIn(_Input):
    start_date: date
    end_date: date


class InstallmentPlanIn(_Input):
    number: int = Field(ge=1, le=1000)
    percent: Decimal = Field(gt=0, le=100, decimal_places=2)
    due_date: date


class ServiceIn(_Input):
    code: Text50
    name: Text200
    amount_eur: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


class ParticipantIn(_Input):
    participant_id: Text50
    first_name: Text100
    last_name: Text100
    services: list[ServiceIn] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self):
        _require_unique([s.code for s in self.services], "codici servizio")
        return self


class PracticeIn(_Input):
    practice_id: Text50
    virtual_iban: Text50
    destination: Text200
    turn: TurnIn
    installments: list[InstallmentPlanIn] = Field(min_length=1)
    participants: list[ParticipantIn] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self):
        _require_unique([i.number for i in self.installments], "numeri rata")
        _require_unique([p.participant_id for p in self.participants], "participant_id")
        if sum(i.percent for i in self.installments) != 100:
            raise ValueError("le percentuali delle rate devono sommare a 100")
        return self


# --- Risposte API -------------------------------------------------------------
# I campi Decimal vengono serializzati come stringhe ("450.00"), mai come float.


class _Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TotalsOut(_Output):
    quota: Decimal
    paid: Decimal
    residual: Decimal
    unallocated: Decimal


class InstallmentOut(_Output):
    number: int
    due_date: date
    amount: Decimal
    paid: Decimal
    residual: Decimal
    status: str  # DA PAGARE / PARZIALE / SALDATA


class ServiceOut(_Output):
    code: str
    name: str
    amount_eur: Decimal


class ParticipantOut(TotalsOut):
    participant_id: str
    first_name: str
    last_name: str
    services: list[ServiceOut]
    installments: list[InstallmentOut]


class AllocationOut(_Output):
    installment_number: int
    amount: Decimal


class MovementOut(_Output):
    movement_id: str
    paid_on: date
    participant_id: str
    participant_name: str
    amount: Decimal
    unallocated: Decimal
    description: str
    allocations: list[AllocationOut]


class PracticeHeaderOut(TotalsOut):
    practice_id: str
    destination: str
    start_date: date
    end_date: date
    virtual_iban: str


class PracticeItemOut(PracticeHeaderOut):
    participant_count: int


class PracticeDetailOut(PracticeHeaderOut):
    installments: list[InstallmentOut]
    residual_rates_2_3: Decimal  # residuo di tutte le rate successive alla prima
    participants: list[ParticipantOut]
    movements: list[MovementOut]
