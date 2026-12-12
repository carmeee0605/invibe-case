"""Logica contabile pura: niente database, solo Decimal."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
MAX_AMOUNT = Decimal("9999999999.99")  # limite di NUMERIC(12, 2)


def money_sum(values) -> Decimal:
    return sum(values, ZERO)


def round_money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_amount(text: str) -> Decimal:
    """Importo di un bonifico: positivo, punto decimale, massimo due decimali."""
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        raise ValueError(f"importo non valido: {text!r}") from None
    if not value.is_finite() or value <= 0 or value > MAX_AMOUNT:
        raise ValueError(f"importo non valido: {text!r}")
    if value != round_money(value):
        raise ValueError(f"importo con più di due decimali: {text!r}")
    return round_money(value)


def split_quota(quota: Decimal, percents: list[Decimal]) -> list[Decimal]:
    """Divide la quota in rate: tutte arrotondate al centesimo, l'ultima è il resto."""
    amounts = [round_money(quota * percent / 100) for percent in percents[:-1]]
    amounts.append(quota - money_sum(amounts))
    return amounts


def normalize_iban(iban: str) -> str:
    return "".join(iban.split()).upper()


def _fold(text: str) -> str:
    """Forma di confronto: ignora maiuscole e accenti ("Nicolò" == "NICOLO")."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _contains_words(text: str, words: str) -> bool:
    """True se `words` compare in `text` come parole intere ("Rossi" non è "Rossini")."""
    pattern = r"\s+".join(re.escape(word) for word in _fold(words).split())
    return re.search(rf"(?<!\w){pattern}(?!\w)", _fold(text)) is not None


def causale_matches(causale: str, practice_id: str, first_name: str, last_name: str) -> bool:
    return all(_contains_words(causale, part) for part in (practice_id, first_name, last_name))


@dataclass(frozen=True)
class OpenInstallment:
    key: int
    number: int
    due_date: date
    residual: Decimal


def allocate(amount: Decimal, installments: list[OpenInstallment]) -> list[tuple[int, Decimal]]:
    """Imputazione a cascata per scadenza. Ritorna [(key rata, importo imputato)].

    L'eventuale eccedenza oltre l'ultima rata non viene imputata.
    """
    allocations = []
    for installment in sorted(installments, key=lambda i: (i.due_date, i.number)):
        part = min(amount, installment.residual)
        if part > 0:
            allocations.append((installment.key, part))
            amount -= part
    return allocations


# --- Riepiloghi ---------------------------------------------------------------


@dataclass(frozen=True)
class InstallmentSummary:
    number: int
    due_date: date
    amount: Decimal
    paid: Decimal  # quota dei bonifici imputata alla rata

    @property
    def residual(self) -> Decimal:
        return self.amount - self.paid

    @property
    def status(self) -> str:
        if self.paid >= self.amount:
            return "SALDATA"
        return "PARZIALE" if self.paid > 0 else "DA PAGARE"


@dataclass(frozen=True)
class Totals:
    quota: Decimal
    paid: Decimal  # tutto l'incassato, eccedenze comprese
    installments: list[InstallmentSummary]

    @property
    def residual(self) -> Decimal:
        return money_sum(i.residual for i in self.installments)

    @property
    def unallocated(self) -> Decimal:
        """Credito: incassato che non copre nessuna rata."""
        return self.paid - money_sum(i.paid for i in self.installments)


@dataclass(frozen=True)
class ParticipantSummary(Totals):
    participant_id: str
    first_name: str
    last_name: str


@dataclass(frozen=True)
class PracticeSummary(Totals):
    practice_id: str
    participants: list[ParticipantSummary]


def sum_installments(rows: list[InstallmentSummary]) -> list[InstallmentSummary]:
    """Somma per numero rata le rate di più partecipanti."""
    result = []
    for number in sorted({r.number for r in rows}):
        same = [r for r in rows if r.number == number]
        result.append(
            InstallmentSummary(
                number=number,
                due_date=same[0].due_date,
                amount=money_sum(r.amount for r in same),
                paid=money_sum(r.paid for r in same),
            )
        )
    return result
