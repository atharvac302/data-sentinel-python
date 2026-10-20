import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import DateTime, Float, Integer, String, Text, create_engine, delete, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from sentinel.config import settings


class Base(DeclarativeBase):
    pass


class ScanRecord(Base):
    __tablename__ = "scans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    status: Mapped[str] = mapped_column(String(20), default="complete")
    quality_score: Mapped[float] = mapped_column(Float)
    row_count: Mapped[int] = mapped_column(Integer)
    column_count: Mapped[int] = mapped_column(Integer)
    result_json: Mapped[str] = mapped_column(Text)


engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def initialize_storage() -> None:
    Base.metadata.create_all(engine)
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.retention_days)
    with SessionLocal.begin() as session:
        session.execute(delete(ScanRecord).where(ScanRecord.created_at < cutoff))


def save_scan(result: dict) -> None:
    with SessionLocal.begin() as session:
        session.add(ScanRecord(
            id=result["scan_id"], source=result["source"], quality_score=result["quality_score"],
            row_count=result["row_count"], column_count=result["column_count"],
            result_json=json.dumps(result, default=str),
        ))


def get_scan(scan_id: str) -> dict | None:
    with SessionLocal() as session:
        record = session.get(ScanRecord, scan_id)
        return json.loads(record.result_json) if record else None


def list_scans(limit: int = 50) -> list[dict]:
    with SessionLocal() as session:
        records = session.scalars(select(ScanRecord).order_by(ScanRecord.created_at.desc()).limit(limit))
        return [{"scan_id": row.id, "source": row.source, "created_at": row.created_at.isoformat(),
                 "quality_score": row.quality_score, "row_count": row.row_count,
                 "column_count": row.column_count} for row in records]
