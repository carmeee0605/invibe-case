"""Connessione al database: SQLite locale di default, PostgreSQL via DATABASE_URL."""

import os
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

SQLITE_URL = f"sqlite:///{(Path(__file__).resolve().parent.parent / 'invibe.db').as_posix()}"


class Base(DeclarativeBase):
    pass


def normalize_database_url(url: str | None) -> str:
    if not url:
        return SQLITE_URL
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


def build_engine(url: str | None = None) -> Engine:
    url = normalize_database_url(url)
    engine = create_engine(url, pool_pre_ping=url.startswith("postgresql"))

    if engine.dialect.name == "sqlite":
        # SQLite ignora le foreign key se non vengono attivate a ogni connessione.
        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")

    return engine


engine = build_engine(os.getenv("DATABASE_URL"))
SessionLocal = sessionmaker(engine)


def get_session():
    """Dipendenza FastAPI: una sessione per richiesta."""
    with SessionLocal() as session:
        yield session


def init_db(bind: Engine = engine) -> None:
    """Crea le tabelle mancanti (non modifica quelle esistenti)."""
    from app import models  # noqa: F401  (registra i modelli su Base)

    Base.metadata.create_all(bind)
