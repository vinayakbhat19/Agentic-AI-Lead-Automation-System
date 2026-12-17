"""SQLAlchemy engine, session factory, and connectivity helpers."""

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.config import settings
from backend.database.base import Base


def _ensure_sqlite_directory(database_url: str) -> None:
    """Create the parent directory for file-backed SQLite databases if needed."""
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)


def _build_engine_kwargs(database_url: str) -> dict:
    """Build SQLAlchemy engine kwargs appropriate for the configured backend."""
    if database_url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {}


_ensure_sqlite_directory(settings.database_url)
engine = create_engine(
    settings.database_url,
    **_build_engine_kwargs(settings.database_url),
)
if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
        """Enforce foreign-key constraints on SQLite connections."""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session, rolling back on errors before closing."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def commit_or_rollback(db: Session) -> None:
    """Commit the active transaction, rolling back cleanly on SQLAlchemy errors."""
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise


def _sync_sqlite_columns() -> None:
    """Add new nullable columns on existing SQLite dev databases if missing."""
    if not settings.database_url.startswith("sqlite"):
        return
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    table_migrations = {
        "leads": {
            "company": "ALTER TABLE leads ADD COLUMN company VARCHAR(255)",
            "location": "ALTER TABLE leads ADD COLUMN location VARCHAR(255)",
            "service_interest": "ALTER TABLE leads ADD COLUMN service_interest VARCHAR(255)",
            "source_metadata": "ALTER TABLE leads ADD COLUMN source_metadata JSON DEFAULT '{}'",
            "is_opted_out": "ALTER TABLE leads ADD COLUMN is_opted_out BOOLEAN DEFAULT 0",
            "opted_out_at": "ALTER TABLE leads ADD COLUMN opted_out_at DATETIME",
            "opt_out_reason": "ALTER TABLE leads ADD COLUMN opt_out_reason VARCHAR(255)",
            "requires_human_review": "ALTER TABLE leads ADD COLUMN requires_human_review BOOLEAN DEFAULT 0",
            "handover_category": "ALTER TABLE leads ADD COLUMN handover_category VARCHAR(50)",
            "handover_reason": "ALTER TABLE leads ADD COLUMN handover_reason TEXT",
            "handover_priority": "ALTER TABLE leads ADD COLUMN handover_priority VARCHAR(20)",
            "review_status": "ALTER TABLE leads ADD COLUMN review_status VARCHAR(30)",
            "assigned_reviewer": "ALTER TABLE leads ADD COLUMN assigned_reviewer VARCHAR(128)",
            "review_outcome": "ALTER TABLE leads ADD COLUMN review_outcome TEXT",
            "handover_at": "ALTER TABLE leads ADD COLUMN handover_at DATETIME",
            "reviewed_at": "ALTER TABLE leads ADD COLUMN reviewed_at DATETIME",
        },
        "incoming_events": {
            "payload_hash": "ALTER TABLE incoming_events ADD COLUMN payload_hash VARCHAR(64)",
        },
        "lead_qualifications": {
            "input_hash": "ALTER TABLE lead_qualifications ADD COLUMN input_hash VARCHAR(64)",
            "score": "ALTER TABLE lead_qualifications ADD COLUMN score INTEGER",
            "classification": "ALTER TABLE lead_qualifications ADD COLUMN classification VARCHAR(20)",
            "confidence": "ALTER TABLE lead_qualifications ADD COLUMN confidence FLOAT",
            "scoring_explanation": "ALTER TABLE lead_qualifications ADD COLUMN scoring_explanation TEXT",
            "signal_breakdown": "ALTER TABLE lead_qualifications ADD COLUMN signal_breakdown JSON DEFAULT '{}'",
            "needs_human_review": "ALTER TABLE lead_qualifications ADD COLUMN needs_human_review BOOLEAN DEFAULT 0",
            "routing_decision": "ALTER TABLE lead_qualifications ADD COLUMN routing_decision VARCHAR(50)",
            "scored_at": "ALTER TABLE lead_qualifications ADD COLUMN scored_at DATETIME",
        },
    }
    with engine.begin() as connection:
        for table_name, migrations in table_migrations.items():
            if table_name not in table_names:
                continue
            existing = {col["name"] for col in inspector.get_columns(table_name)}
            for col_name, ddl in migrations.items():
                if col_name not in existing:
                    connection.execute(text(ddl))


def init_db() -> None:
    """Create all registered ORM tables if they do not already exist."""
    import backend.database.models  # noqa: F401  Ensure ORM models are registered on Base.metadata

    _ensure_sqlite_directory(settings.database_url)
    Base.metadata.create_all(bind=engine)
    _sync_sqlite_columns()


def check_db_connection() -> bool:
    """Verify database connectivity by executing a lightweight SELECT 1 query."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        return False
