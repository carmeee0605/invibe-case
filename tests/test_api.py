"""Test API con TestClient su un SQLite temporaneo, mai su DATABASE_URL."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import main
from app.database import build_engine, get_session
from app.routes import DEMO_PAYMENTS, DEMO_PRACTICE

HEADER = "id_movimento,data,iban_virtuale,importo,causale\n"


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = build_engine(f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    factory = sessionmaker(engine)

    def test_session():
        with factory() as session:
            yield session

    monkeypatch.setattr(main, "engine", engine)  # usato dal lifespan per init_db
    main.app.dependency_overrides[get_session] = test_session
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()
    engine.dispose()


def load_demo(client):
    assert client.post("/api/demo/load-practice").status_code == 200
    assert client.post("/api/demo/load-payments").status_code == 200


def upload(client, url, name, content):
    return client.post(url, files={"file": (name, content)})


def detail(client):
    return client.get("/api/practices/CASE-1001").json()


# --- Pagine e stato -----------------------------------------------------------


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "sqlite"}
    assert client.head("/health").status_code == 200


def test_api_status(client):
    response = client.get("/api/status")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "sqlite"}


def test_index_and_static_files(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "InVibe — Mini Gestionale Pratiche" in response.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200


@pytest.mark.parametrize("url", ["/", "/static/app.js", "/static/styles.css"])
def test_frontend_is_revalidated_after_a_deploy(client, url):
    """Senza Cache-Control il browser può riusare una copia vecchia senza chiedere al server."""
    response = client.get(url)
    assert response.headers["cache-control"] == "no-cache"

    cached = client.get(url, headers={"If-None-Match": response.headers["etag"]})
    assert cached.headers["cache-control"] == "no-cache"


def test_docs(client):
    assert client.get("/docs").status_code == 200


# --- Flusso demo --------------------------------------------------------------


def test_demo_flow(client):
    assert client.post("/api/demo/load-practice").json() == {
        "practice_id": "CASE-1001",
        "created": True,
    }
    assert client.post("/api/demo/load-payments").json() == {
        "imported": ["TX-001", "TX-002"],
        "duplicates": [],
        "skipped": [],
    }

    data = detail(client)
    assert data["virtual_iban"] == "DEMO-IBAN-1001"
    assert data["destination"] == "Zante"
    assert (data["start_date"], data["end_date"]) == ("2027-07-12", "2027-07-19")
    assert (data["quota"], data["paid"], data["residual"], data["unallocated"]) == (
        "800.00", "250.00", "550.00", "0.00",
    )
    assert data["residual_rates_2_3"] == "480.00"
    assert [
        (i["number"], i["due_date"], i["amount"], i["paid"], i["residual"], i["status"])
        for i in data["installments"]
    ] == [
        (1, "2026-12-15", "320.00", "250.00", "70.00", "PARZIALE"),
        (2, "2027-02-15", "240.00", "0.00", "240.00", "DA PAGARE"),
        (3, "2027-04-15", "240.00", "0.00", "240.00", "DA PAGARE"),
    ]

    mario, giulia = data["participants"]
    assert (mario["quota"], mario["paid"], mario["residual"]) == ("450.00", "150.00", "300.00")
    assert [(s["code"], s["amount_eur"]) for s in mario["services"]] == [
        ("PACKAGE", "350.00"),
        ("NAVETTA", "100.00"),
    ]
    assert [i["residual"] for i in mario["installments"]] == ["30.00", "135.00", "135.00"]
    assert (giulia["quota"], giulia["paid"], giulia["residual"]) == ("350.00", "100.00", "250.00")

    first = data["movements"][0]
    assert (first["movement_id"], first["paid_on"], first["participant_name"]) == (
        "TX-001", "2026-11-20", "Mario Rossi",
    )
    assert first["allocations"] == [{"installment_number": 1, "amount": "150.00"}]

    [item] = client.get("/api/practices").json()
    assert item["practice_id"] == "CASE-1001"
    assert item["participant_count"] == 2
    assert (item["quota"], item["paid"], item["residual"]) == ("800.00", "250.00", "550.00")


def test_demo_endpoints_are_idempotent(client):
    load_demo(client)
    before = detail(client)

    assert client.post("/api/demo/load-practice").json()["created"] is False
    again = client.post("/api/demo/load-payments").json()

    assert again == {"imported": [], "duplicates": ["TX-001", "TX-002"], "skipped": []}
    assert detail(client) == before


def test_demo_payments_without_practice_are_skipped(client):
    result = client.post("/api/demo/load-payments").json()

    assert result["imported"] == []
    assert [row["movement_id"] for row in result["skipped"]] == ["TX-001", "TX-002"]


def test_statuses_and_unallocated_credit(client):
    load_demo(client)
    csv = HEADER + "TX-003,2026-12-01,DEMO-IBAN-1001,500.00,CASE-1001 Mario Rossi\n"
    upload(client, "/api/payments/import", "extra.csv", csv)

    data = detail(client)
    mario = data["participants"][0]
    assert [i["status"] for i in mario["installments"]] == ["SALDATA"] * 3
    assert mario["unallocated"] == data["unallocated"] == "200.00"
    movement = data["movements"][-1]
    assert movement["unallocated"] == "200.00"
    assert [a["amount"] for a in movement["allocations"]] == ["30.00", "135.00", "135.00"]


# --- Upload -------------------------------------------------------------------


def test_upload_json_and_csv(client):
    practice = upload(client, "/api/practices/import", "p.json", DEMO_PRACTICE.read_bytes())
    payments = upload(client, "/api/payments/import", "m.csv", DEMO_PAYMENTS.read_bytes())

    assert practice.json() == {"practice_id": "CASE-1001", "created": True}
    assert payments.json()["imported"] == ["TX-001", "TX-002"]

    again = upload(client, "/api/practices/import", "p.json", DEMO_PRACTICE.read_bytes())
    assert again.json()["created"] is False


@pytest.mark.parametrize(
    "content, status",
    [
        (b"{non json", 400),
        (b"", 400),
        (b"\xff\xfe\x00", 400),
        (b"[" * 100_000, 400),
        (b"[1, 2]", 422),
        (b"{}", 422),
        (DEMO_PRACTICE.read_bytes().replace(b'"percent": 40', b'"percent": 50'), 422),
        (DEMO_PRACTICE.read_bytes().replace(b'"number": 1,', b'"number": 1e30,'), 422),
    ],
    ids=["sintassi", "vuoto", "binario", "annidato", "lista", "campi", "percentuali", "enorme"],
)
def test_bad_practice_file(client, content, status):
    response = upload(client, "/api/practices/import", "p.json", content)

    assert response.status_code == status
    assert response.json()["detail"]
    assert client.get("/api/practices").json() == []


def test_iban_of_another_practice_is_rejected(client):
    load_demo(client)
    content = DEMO_PRACTICE.read_bytes().replace(b"CASE-1001", b"CASE-2002")

    response = upload(client, "/api/practices/import", "p.json", content)

    assert response.status_code == 422
    assert "IBAN" in response.json()["detail"]


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"id_movimento;data\n",
        b"\xff\xfe\x00",
        HEADER.encode() + b'TX-1,2026-11-20,X,10.00,"' + b"a" * 200_000,
    ],
    ids=["vuoto", "intestazione", "binario", "campo-enorme"],
)
def test_bad_csv_file(client, content):
    response = upload(client, "/api/payments/import", "m.csv", content)

    assert response.status_code == 400
    assert response.json()["detail"]


@pytest.mark.parametrize("url", ["/api/practices/import", "/api/payments/import"])
def test_upload_without_file(client, url):
    assert client.post(url).status_code == 422


# --- Reset ed errori ----------------------------------------------------------


def test_reset(client):
    load_demo(client)

    assert client.post("/api/demo/reset").json() == {"status": "ok"}
    assert client.get("/api/practices").json() == []
    assert client.get("/api/practices/CASE-1001").status_code == 404

    load_demo(client)  # si riparte da zero senza duplicati
    assert detail(client)["paid"] == "250.00"


def test_unknown_practice_is_404(client):
    response = client.get("/api/practices/CASE-9999")

    assert response.status_code == 404
    assert "CASE-9999" in response.json()["detail"]
