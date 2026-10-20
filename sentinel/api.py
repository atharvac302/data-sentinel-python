import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, ValidationError
from starlette.responses import Response

from sentinel.analysis import AnalysisError, analyze
from sentinel.config import settings
from sentinel.sources import read_postgres, read_upload
from sentinel.storage import get_scan, initialize_storage, list_scans, save_scan

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("data_sentinel")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        initialize_storage()
    except Exception as exc:
        logger.error("Storage initialization failed (%s)", exc.__class__.__name__)
        raise RuntimeError("Could not initialize scan storage.") from exc
    yield


app = FastAPI(title="Data Sentinel API", version="1.0.0", lifespan=lifespan,
              description="Explainable data quality checks and anomaly detection.")
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def authorize(x_api_key: str | None = Depends(api_key_header)) -> None:
    if len(settings.api_key) < 32:
        raise HTTPException(status_code=503, detail="API_KEY must be configured with at least 32 characters.")
    if not hmac.compare_digest(x_api_key or "", settings.api_key):
        raise HTTPException(status_code=401, detail="A valid API key is required.")


class RequestBodyLimit:
    """Bound request bodies before FastAPI parses multipart or JSON content."""
    def __init__(self, app, max_bytes: int, upload_max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes
        self.upload_max_bytes = upload_max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self.upload_max_bytes if scope.get("path") == "/scans/upload" else self.max_bytes
        headers = dict(scope.get("headers", []))
        length = headers.get(b"content-length")
        if length:
            try:
                if int(length) > limit:
                    await Response('{"detail":"Request body is too large."}', status_code=413,
                                   media_type="application/json")(scope, receive, send)
                    return
            except ValueError:
                await Response('{"detail":"Invalid content length."}', status_code=400,
                               media_type="application/json")(scope, receive, send)
                return

        received = 0

        async def bounded_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise RequestBodyTooLarge
            return message

        try:
            await self.app(scope, bounded_receive, send)
        except RequestBodyTooLarge:
            await Response('{"detail":"Request body is too large."}', status_code=413,
                           media_type="application/json")(scope, receive, send)


class RequestBodyTooLarge(Exception):
    pass


app.add_middleware(RequestBodyLimit, max_bytes=256 * 1024,
                   upload_max_bytes=settings.max_upload_mb * 1024 * 1024 + 1024 * 1024)


class ScanRules(BaseModel):
    required_columns: list[str] = Field(default_factory=list)
    unique_columns: list[str] = Field(default_factory=list)
    numeric_ranges: dict[str, tuple[float | None, float | None]] = Field(default_factory=dict)
    allowed_values: dict[str, list[str]] = Field(default_factory=dict)
    regex_patterns: dict[str, str] = Field(default_factory=dict)
    baseline_schema: dict[str, str] | None = None


class DatabaseScanRequest(BaseModel):
    database_url: str = Field(min_length=1, max_length=2048)
    table_name: str = Field(min_length=1, max_length=128)
    schema_name: str | None = Field(default=None, max_length=128, alias="schema")
    use_ml: bool = True
    rules: ScanRules = Field(default_factory=ScanRules)


@app.exception_handler(Exception)
async def unexpected_error_handler(_, exc: Exception):
    logger.error("Unhandled request error (%s)", exc.__class__.__name__)
    return JSONResponse(status_code=500, content={"detail": "The request could not be completed."})


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "data-sentinel"}


@app.post("/scans/upload", dependencies=[Depends(authorize)], status_code=201)
async def scan_upload(file: UploadFile = File(...), sheet: str = Form("0"), use_ml: bool = Form(True),
                      rules: str = Form("{}", max_length=64_000)) -> dict:
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    await file.close()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Upload exceeds {settings.max_upload_mb} MB.")
    try:
        sheet_value = int(sheet) if sheet.isdigit() else sheet
        scan_rules = ScanRules.model_validate_json(rules)
        frame = await run_in_threadpool(read_upload, file.filename or "upload", data, sheet_value)
        result = await run_in_threadpool(analyze, frame, file.filename or "upload",
                                         use_ml=use_ml, **scan_rules.model_dump())
        await run_in_threadpool(save_scan, result)
        return result
    except (AnalysisError, ValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("Upload scan failed (%s)", exc.__class__.__name__)
        raise HTTPException(status_code=500, detail="The scan failed. Check the file and service logs.") from exc


@app.post("/scans/database", dependencies=[Depends(authorize)], status_code=201)
def scan_database(request: DatabaseScanRequest) -> dict:
    try:
        frame = read_postgres(request.database_url, request.table_name, request.schema_name)
        result = analyze(frame, f"PostgreSQL: {request.schema_name + '.' if request.schema_name else ''}{request.table_name}",
                         use_ml=request.use_ml, **request.rules.model_dump())
        save_scan(result)
        return result
    except AnalysisError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.error("Database scan failed (%s)", exc.__class__.__name__)
        raise HTTPException(status_code=500, detail="The scan failed. Check the connection and service logs.") from exc


@app.get("/scans", dependencies=[Depends(authorize)])
def scans(limit: int = 50) -> list[dict]:
    try:
        return list_scans(max(1, min(limit, 200)))
    except Exception as exc:
        logger.error("Could not list scans (%s)", exc.__class__.__name__)
        raise HTTPException(status_code=500, detail="Could not load scan history.") from exc


@app.get("/scans/{scan_id}", dependencies=[Depends(authorize)])
def scan(scan_id: str) -> dict:
    try:
        result = get_scan(scan_id)
    except Exception as exc:
        logger.error("Could not retrieve scan (%s)", exc.__class__.__name__)
        raise HTTPException(status_code=500, detail="Could not retrieve the scan.") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Scan not found.")
    return result
