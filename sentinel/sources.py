from io import BytesIO
from pathlib import Path
import re

import pandas as pd
from sqlalchemy import MetaData, Table, create_engine, select
from sqlalchemy.engine import make_url

from sentinel.analysis import AnalysisError
from sentinel.config import settings


def read_upload(name: str, content: bytes, sheet_name: str | int = 0) -> pd.DataFrame:
    suffix = Path(name).suffix.lower()
    try:
        if suffix == ".csv":
            frame = pd.read_csv(BytesIO(content), nrows=settings.max_rows + 1)
        elif suffix in {".xlsx", ".xlsm"}:
            frame = pd.read_excel(BytesIO(content), sheet_name=sheet_name, nrows=settings.max_rows + 1)
        elif suffix == ".xls":
            raise AnalysisError("Legacy .xls files are not supported. Save the workbook as .xlsx.")
        else:
            raise AnalysisError("Unsupported file type. Upload a .csv, .xlsx, or .xlsm file.")
    except AnalysisError:
        raise
    except (ValueError, OSError, UnicodeError, ImportError) as exc:
        raise AnalysisError(f"Could not read the uploaded file: {exc}") from exc
    if len(frame) > settings.max_rows:
        raise AnalysisError(f"File exceeds the {settings.max_rows:,}-row limit.")
    return frame


def read_postgres(database_url: str, table_name: str, schema: str | None = None) -> pd.DataFrame:
    try:
        parsed = make_url(database_url)
        if parsed.drivername not in {"postgresql", "postgresql+psycopg"}:
            raise AnalysisError("Only PostgreSQL connection URLs are accepted.")
        allowed_hosts = {host.strip().lower() for host in settings.postgres_allowed_hosts.split(",") if host.strip()}
        if not parsed.host or parsed.host.lower() not in allowed_hosts:
            raise AnalysisError("Database host is not in the configured POSTGRES_ALLOWED_HOSTS allowlist.")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
            raise AnalysisError("Table name contains unsupported characters.")
        if schema and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", schema):
            raise AnalysisError("Schema name contains unsupported characters.")
        engine = create_engine(parsed, pool_pre_ping=True, connect_args={
            "connect_timeout": 8, "options": "-c statement_timeout=30000",
        })
        try:
            metadata = MetaData()
            table = Table(table_name, metadata, schema=schema, autoload_with=engine)
            if len(table.columns) > settings.max_columns:
                raise AnalysisError(f"Table exceeds the {settings.max_columns}-column scan limit.")
            with engine.connect() as connection:
                result = connection.execution_options(stream_results=True).execute(
                    select(table).limit(settings.max_rows + 1)
                )
                columns = result.keys()
                batches = []
                total_bytes = 0
                max_bytes = settings.max_database_scan_mb * 1024 * 1024
                while rows := result.fetchmany(64):
                    batch = pd.DataFrame(rows, columns=columns)
                    total_bytes += int(batch.memory_usage(index=False, deep=True).sum())
                    if total_bytes > max_bytes:
                        raise AnalysisError(f"Table exceeds the {settings.max_database_scan_mb} MB scan-memory limit.")
                    batches.append(batch)
                frame = pd.concat(batches, ignore_index=True) if batches else pd.DataFrame(columns=columns)
        finally:
            engine.dispose()
    except AnalysisError:
        raise
    except Exception as exc:
        raise AnalysisError("Could not read PostgreSQL table. Check connectivity, table access, and grants.") from exc
    if len(frame) > settings.max_rows:
        raise AnalysisError(f"Table exceeds the {settings.max_rows:,}-row scan limit.")
    return frame
