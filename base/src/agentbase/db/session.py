from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from agentbase.config import settings

engine = create_engine(settings.database_url, future=True)
SessionLocal = sessionmaker(bind=engine, future=True, expire_on_commit=False)


def get_session() -> Session:
    return SessionLocal()
