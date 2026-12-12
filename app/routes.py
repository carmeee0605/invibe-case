"""Endpoint REST. La logica sta in services.py: qui solo HTTP ed errori."""

import csv
import json
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from app import services
from app.database import get_session
from app.schemas import PracticeDetailOut, PracticeItemOut

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"
DEMO_PRACTICE = SAMPLE_DIR / "prenotazione_demo_conforme_word.json"
DEMO_PAYMENTS = SAMPLE_DIR / "movimenti_bancari_demo_conforme_word.csv"

router = APIRouter()


def _import_practice(session: Session, payload: bytes) -> dict:
    """400 se il file non è JSON leggibile, 422 se i dati non sono validi."""
    try:
        return asdict(services.import_practice(session, payload))
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
        raise HTTPException(400, f"Il file non è un JSON valido (UTF-8): {error}") from None
    except ValidationError as error:
        problems = [
            f"{'.'.join(map(str, e['loc'])) or 'pratica'}: {e['msg']}" for e in error.errors()
        ]
        raise HTTPException(422, "Dati della pratica non validi: " + "; ".join(problems)) from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except DataError:
        raise HTTPException(422, "Valori non accettati dal database") from None
    except IntegrityError:
        raise HTTPException(409, "Conflitto con dati già presenti") from None


def _import_payments(session: Session, content: bytes) -> dict:
    """400 se il file intero è illeggibile; le singole righe errate finiscono in `skipped`."""
    try:
        return asdict(services.import_payments_csv(session, content))
    except UnicodeDecodeError:
        raise HTTPException(400, "Il file CSV deve essere codificato in UTF-8") from None
    except (ValueError, csv.Error, DataError) as error:
        raise HTTPException(400, f"CSV non valido: {error}") from None
    except IntegrityError:
        raise HTTPException(409, "Conflitto con un import in corso: riprova") from None


@router.get("/api/status")  # per il badge: alcuni ad-blocker bloccano /health
@router.head("/health", include_in_schema=False)  # a parte: insieme duplica l'operationId
@router.get("/health")
def health(session: Session = Depends(get_session)):
    session.execute(text("SELECT 1"))
    return {"status": "ok", "database": session.get_bind().dialect.name}


@router.post("/api/practices/import")
def import_practice(file: UploadFile, session: Session = Depends(get_session)):
    return _import_practice(session, file.file.read())


@router.post("/api/payments/import")
def import_payments(file: UploadFile, session: Session = Depends(get_session)):
    return _import_payments(session, file.file.read())


@router.post("/api/demo/load-practice")
def load_demo_practice(session: Session = Depends(get_session)):
    return _import_practice(session, DEMO_PRACTICE.read_bytes())


@router.post("/api/demo/load-payments")
def load_demo_payments(session: Session = Depends(get_session)):
    return _import_payments(session, DEMO_PAYMENTS.read_bytes())


@router.post("/api/demo/reset")
def reset_demo(session: Session = Depends(get_session)):
    services.reset_data(session)
    return {"status": "ok"}


@router.get("/api/practices", response_model=list[PracticeItemOut])
def list_practices(session: Session = Depends(get_session)):
    return services.list_practices(session)


@router.get("/api/practices/{practice_id}", response_model=PracticeDetailOut)
def get_practice(practice_id: str, session: Session = Depends(get_session)):
    try:
        return services.get_practice_detail(session, practice_id)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
