from collections.abc import Generator
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings

db_url = settings.database_url

# Normalize legacy postgres:// url prefixes for Neon / cloud Postgres
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)

engine_kwargs = {}
if db_url.startswith("sqlite"):
    engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    # Serverless cloud PostgreSQL (Neon / Supabase) optimizations:
    # pool_pre_ping verifies connection viability before use (vital for Neon serverless auto-suspend)
    # pool_recycle prevents stale connections across idle periods
    engine_kwargs["pool_pre_ping"] = True
    engine_kwargs["pool_recycle"] = 300

# Attempt engine creation with fallback to psycopg2 if default / explicit driver fails
try:
    engine = create_engine(db_url, **engine_kwargs)
    # Test dialect loader to catch driver import errors immediately on startup
    _ = engine.dialect.dbapi
except (ImportError, ModuleNotFoundError) as exc:
    # If connection string requested psycopg (psycopg v3) or default driver failed, fall back to psycopg2
    if "postgresql" in db_url and "psycopg2" not in db_url:
        fallback_url = db_url
        if "postgresql+psycopg://" in fallback_url:
            fallback_url = fallback_url.replace("postgresql+psycopg://", "postgresql+psycopg2://", 1)
        elif fallback_url.startswith("postgresql://"):
            fallback_url = fallback_url.replace("postgresql://", "postgresql+psycopg2://", 1)
        engine = create_engine(fallback_url, **engine_kwargs)
    else:
        raise exc

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db() -> Generator:
    """Dependency for providing a transactional database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
