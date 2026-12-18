from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings

ENGINE_OPTIONS = {
    # Checks a connection still works before using it, and replaces it if not
    # (for example after a hosted database closed it while idle)
    "pool_pre_ping": True,
    # PostgreSQL's default, written out because selling, returns and
    # idempotency keys depend on it: in READ COMMITTED every statement sees
    # everything committed before it started, so a statement run after waiting
    # for a lock sees what the lock holder saved. See app/services/sales.py.
    # The tests build their engine with these same options.
    "isolation_level": "READ COMMITTED",
    # Database errors leave out the values being saved, so a failed INSERT
    # can never write a password hash or an Idempotency-Key into the logs
    "hide_parameters": True,
}

engine = create_engine(settings.database_url, **ENGINE_OPTIONS)

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
