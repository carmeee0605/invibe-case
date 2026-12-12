"""Test contabili. Usano sempre SQLite in memoria, mai DATABASE_URL."""

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import domain, services
from app.database import Base, build_engine, init_db, normalize_database_url
from app.models import Payment, PaymentAllocation

ROOT = Path(__file__).resolve().parent.parent
PRACTICE_JSON = ROOT / "sample_data" / "prenotazione_demo_conforme_word.json"
BANK_CSV = ROOT / "sample_data" / "movimenti_bancari_demo_conforme_word.csv"

HEADER = "id_movimento,data,iban_virtuale,importo,causale\n"
IBAN = "DEMO-IBAN-1001"


def D(value: str) -> Decimal:
    return Decimal(value)


@pytest.fixture
def session():
    engine = build_engine("sqlite://")
    init_db(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def practice(session):
    services.import_practice(session, PRACTICE_JSON.read_bytes())
    return session


@pytest.fixture
def paid_practice(practice):
    services.import_payments_csv(practice, BANK_CSV.read_bytes())
    return practice


def summary(session):
    return services.get_practice_summary(session, "CASE-1001")


def csv_of(*rows: str) -> str:
    return HEADER + "".join(row + "\n" for row in rows)


def table_counts(session) -> dict[str, int]:
    return {
        table.name: session.scalar(select(func.count()).select_from(table))
        for table in Base.metadata.sorted_tables
    }


def allocations_of(session, movement_id: str) -> list[Decimal]:
    payment = session.scalar(select(Payment).where(Payment.movement_id == movement_id))
    rows = sorted(payment.allocations, key=lambda a: a.installment_pk)
    return [a.allocated_amount for a in rows]


# --- End-to-end sui file reali ------------------------------------------------


@pytest.mark.parametrize(
    "name, quota, rates, paid, residual, residuals",
    [
        ("Mario Rossi", "450.00", ["180.00", "135.00", "135.00"], "150.00", "300.00",
         ["30.00", "135.00", "135.00"]),
        ("Giulia Bianchi", "350.00", ["140.00", "105.00", "105.00"], "100.00", "250.00",
         ["40.00", "105.00", "105.00"]),
    ],
)
def test_participant_values(paid_practice, name, quota, rates, paid, residual, residuals):
    person = next(
        p for p in summary(paid_practice).participants if f"{p.first_name} {p.last_name}" == name
    )
    assert person.quota == D(quota)
    assert [i.amount for i in person.installments] == [D(r) for r in rates]
    assert person.paid == D(paid)
    assert person.residual == D(residual)
    assert [i.residual for i in person.installments] == [D(r) for r in residuals]
    assert person.unallocated == D("0.00")


def test_practice_values(paid_practice):
    result = summary(paid_practice)
    assert result.quota == D("800.00")
    assert [i.amount for i in result.installments] == [D("320.00"), D("240.00"), D("240.00")]
    assert result.paid == D("250.00")
    assert result.residual == D("550.00")
    assert result.installments[0].residual == D("70.00")
    assert result.installments[1].residual + result.installments[2].residual == D("480.00")


def test_allocations_are_traced(paid_practice):
    assert allocations_of(paid_practice, "TX-001") == [D("150.00")]
    assert allocations_of(paid_practice, "TX-002") == [D("100.00")]


def test_amounts_read_from_db_are_decimal(paid_practice):
    paid_practice.expire_all()
    amounts = paid_practice.scalars(select(PaymentAllocation.allocated_amount)).all()
    assert amounts and all(isinstance(a, Decimal) for a in amounts)


# --- Arrotondamento -----------------------------------------------------------


@pytest.mark.parametrize(
    "quota, expected",
    [
        ("100.01", ["40.00", "30.00", "30.01"]),
        ("33.35", ["13.34", "10.01", "10.00"]),  # 10.005 -> 10.01 (HALF_UP)
        ("0.05", ["0.02", "0.02", "0.01"]),
    ],
)
def test_split_quota_rounding(quota, expected):
    amounts = domain.split_quota(D(quota), [D("40"), D("30"), D("30")])
    assert amounts == [D(e) for e in expected]
    assert sum(amounts) == D(quota)


# --- Imputazione a cascata ----------------------------------------------------


def test_second_transfer_cascades_over_installments(paid_practice):
    services.import_payments_csv(
        paid_practice, csv_of(f"TX-003,2026-12-01,{IBAN},250.00,CASE-1001 Mario Rossi")
    )
    mario = summary(paid_practice).participants[0]

    assert allocations_of(paid_practice, "TX-003") == [D("30.00"), D("135.00"), D("85.00")]
    assert [i.residual for i in mario.installments] == [D("0.00"), D("0.00"), D("50.00")]
    assert mario.paid == D("400.00")
    assert mario.residual == D("50.00")


def test_overpayment_becomes_unallocated_credit(paid_practice):
    services.import_payments_csv(
        paid_practice, csv_of(f"TX-003,2026-12-01,{IBAN},500.00,CASE-1001 Mario Rossi")
    )
    mario, giulia = summary(paid_practice).participants

    assert mario.residual == D("0.00")
    assert mario.unallocated == D("200.00")
    assert giulia.residual == D("250.00")  # il credito non passa ad altri


def test_allocation_order_is_due_date_then_number():
    installments = [
        domain.OpenInstallment(3, 3, date(2027, 4, 15), D("10.00")),
        domain.OpenInstallment(2, 2, date(2027, 2, 15), D("10.00")),
        domain.OpenInstallment(1, 1, date(2027, 2, 15), D("10.00")),
    ]
    assert domain.allocate(D("25.00"), installments) == [
        (1, D("10.00")),
        (2, D("10.00")),
        (3, D("5.00")),
    ]


# --- Idempotenza --------------------------------------------------------------


def test_double_import_does_not_duplicate(paid_practice):
    before_counts, before_summary = table_counts(paid_practice), summary(paid_practice)

    practice_again = services.import_practice(paid_practice, PRACTICE_JSON.read_bytes())
    csv_again = services.import_payments_csv(paid_practice, BANK_CSV.read_bytes())

    assert practice_again.created is False
    assert csv_again.imported == [] and csv_again.skipped == []
    assert csv_again.duplicates == ["TX-001", "TX-002"]
    assert table_counts(paid_practice) == before_counts
    assert summary(paid_practice) == before_summary


def test_same_movement_twice_in_one_file(practice):
    row = f"TX-009,2026-11-20,{IBAN},10.00,CASE-1001 Mario Rossi"
    result = services.import_payments_csv(practice, csv_of(row, row))

    assert result.imported == ["TX-009"]
    assert result.duplicates == ["TX-009"]
    assert summary(practice).paid == D("10.00")


# --- Righe anomale e formato file ---------------------------------------------


@pytest.mark.parametrize(
    "row, reason",
    [
        ("BAD,2026-11-20,IBAN-IGNOTO,10.00,CASE-1001 Mario Rossi", "IBAN"),
        (f"BAD,2026-11-20,{IBAN},10.00,Mario Rossi", "causale"),
        (f"BAD,2026-11-20,{IBAN},10.00,CASE-10011 Mario Rossi", "causale"),
        (f"BAD,2026-11-20,{IBAN},10.00,CASE-1001 Mario Rossini", "causale"),
        (f"BAD,2026-11-20,{IBAN},10.00,CASE-1001 Mario Rossi e Giulia Bianchi", "ambigua"),
        (f"BAD,2026-11-20,{IBAN},abc,CASE-1001 Mario Rossi", "importo"),
        (f"BAD,2026-11-20,{IBAN},NaN,CASE-1001 Mario Rossi", "importo"),
        (f"BAD,2026-11-20,{IBAN},-10.00,CASE-1001 Mario Rossi", "importo"),
        (f"BAD,2026-11-20,{IBAN},10.005,CASE-1001 Mario Rossi", "decimali"),
        (f'BAD,2026-11-20,{IBAN},"10,00",CASE-1001 Mario Rossi', "importo"),
        (f"BAD,2026-11-20,{IBAN},10,00,CASE-1001 Mario Rossi", "colonne"),
        (f"BAD,2026-11-20,{IBAN},10.00", "colonne"),
        (f"BAD,20/11/2026,{IBAN},10.00,CASE-1001 Mario Rossi", "data"),
        (f",2026-11-20,{IBAN},10.00,CASE-1001 Mario Rossi", "id_movimento"),
    ],
)
def test_bad_row_is_skipped_without_blocking_batch(practice, row, reason):
    good = f"OK,2026-11-20,{IBAN},10.00,CASE-1001 Giulia Bianchi"
    result = services.import_payments_csv(practice, csv_of(row, good))

    assert result.imported == ["OK"]
    assert len(result.skipped) == 1
    assert result.skipped[0].line == 2
    assert reason in result.skipped[0].reason
    assert summary(practice).paid == D("10.00")


def test_utf8_bom_and_case_insensitive_causale(practice):
    content = csv_of(f"TX-010,2026-11-20,{IBAN},10.00,saldo case-1001 ROSSI  mario")
    result = services.import_payments_csv(practice, content.encode("utf-8-sig"))

    assert result.imported == ["TX-010"]


@pytest.mark.parametrize(
    "registered, written",
    [
        ("Nicolò", "Nicolo"),
        ("Nicolò", "NICOLO'"),
        ("Nicolo", "Nicolò"),
        ("Nicolò", "Nicolo\u0300"),  # accento scomposto (NFD)
    ],
)
def test_causale_matching_ignores_accents(session, registered, written):
    payload = PRACTICE_JSON.read_text(encoding="utf-8").replace('"Mario"', f'"{registered}"')
    services.import_practice(session, payload)

    result = services.import_payments_csv(
        session, csv_of(f"TX-011,2026-11-20,{IBAN},10.00,CASE-1001 {written} Rossi")
    )

    assert result.imported == ["TX-011"]
    assert summary(session).participants[0].paid == D("10.00")


def test_csv_without_required_columns_is_rejected(practice):
    with pytest.raises(ValueError, match="colonne mancanti"):
        services.import_payments_csv(practice, "id_movimento;data\n")


def test_practice_with_wrong_percentages_is_rejected(session):
    payload = PRACTICE_JSON.read_text(encoding="utf-8").replace('"percent": 40', '"percent": 50')
    with pytest.raises(ValueError, match="100"):
        services.import_practice(session, payload)


# --- Configurazione e schema --------------------------------------------------


@pytest.mark.parametrize("prefix", ["postgres://", "postgresql://", "postgresql+psycopg://"])
def test_postgres_url_is_normalized(prefix):
    assert normalize_database_url(prefix + "u:p@host/db") == "postgresql+psycopg://u:p@host/db"


def test_missing_url_falls_back_to_sqlite():
    assert normalize_database_url(None).endswith("/invibe.db")


def test_schema_sql_has_same_tables_and_columns_as_models():
    sql = re.sub(r"--.*", "", (ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
    tables = {}
    for name, body in re.findall(r"CREATE TABLE (\w+) \((.*?)\n\);", sql, flags=re.S):
        first_words = (line.split()[0] for line in body.splitlines() if line.strip())
        tables[name] = {w for w in first_words if w not in ("PRIMARY", "UNIQUE")}

    assert tables == {t.name: set(t.columns.keys()) for t in Base.metadata.sorted_tables}
