
"""
Khoster database configuration.

Provides the SQLAlchemy engine, declarative base,
database sessions and connection verification.
"""

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


# ==========================================
# DATABASE ENGINE
# ==========================================

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=5,
    max_overflow=10,
    pool_recycle=1800,
    echo=False,
)


# ==========================================
# DATABASE SESSION FACTORY
# ==========================================

SessionLocal = sessionmaker(
    bind=engine,
    class_=Session,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


# ==========================================
# SQLALCHEMY MODEL BASE
# ==========================================

class Base(DeclarativeBase):
    """Base class for all Khoster database models."""

    pass


# ==========================================
# FASTAPI DATABASE DEPENDENCY
# ==========================================

def get_db() -> Generator[Session, None, None]:
    """
    Provide a database session to an API request.

    The session is always closed after the request,
    including when an exception occurs.
    """

    db = SessionLocal()

    try:
        yield db
    finally:
        db.close()


# ==========================================
# DATABASE CONNECTION CHECK
# ==========================================

def verify_database_connection() -> None:
    """
    Verify that PostgreSQL is reachable.

    Raises a SQLAlchemy exception if the connection
    or test query fails.
    """

    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
