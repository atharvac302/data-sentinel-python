import unittest
from unittest.mock import patch
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import create_engine, delete
from sqlalchemy.engine import URL

import sentinel.storage as storage
from sentinel.analysis import AnalysisError
from sentinel.api import RequestBodyLimit, authorize, scan, scan_upload, app
from sentinel.config import settings
from sentinel.sources import read_postgres


def run_immediate(coroutine):
    """Drive API coroutines that only await immediate, non-I/O test doubles."""
    try:
        yielded = coroutine.send(None)
    except StopIteration as result:
        return result.value
    raise AssertionError(f"Unexpected asynchronous suspension: {yielded!r}")


class FakeUpload:
    filename = "orders.csv"

    async def read(self, _limit):
        return b"id,status\n1,open\n1,bad\n"

    async def close(self):
        return None


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = Path(__file__).with_name("data_sentinel_test.db")
        storage.engine = create_engine(URL.create("sqlite", database=str(cls.db_path)))
        storage.SessionLocal.configure(bind=storage.engine)
        storage.initialize_storage()
        settings.api_key = "test-only-api-key-with-at-least-32-chars"

    @classmethod
    def tearDownClass(cls):
        storage.engine.dispose()
        cls.db_path.unlink(missing_ok=True)

    def setUp(self):
        with storage.SessionLocal.begin() as session:
            session.execute(delete(storage.ScanRecord))

    def test_api_schema_builds(self):
        schema = app.openapi()
        self.assertIn("/scans/upload", schema["paths"])
        self.assertIn("/scans/database", schema["paths"])

    def test_api_key_enforcement(self):
        with self.assertRaises(HTTPException) as error:
            run_immediate(authorize(None))
        self.assertEqual(error.exception.status_code, 401)
        run_immediate(authorize(settings.api_key))
        prior = settings.api_key
        settings.api_key = ""
        try:
            with self.assertRaises(HTTPException) as error:
                run_immediate(authorize(None))
            self.assertEqual(error.exception.status_code, 503)
        finally:
            settings.api_key = prior

    def test_upload_request_size_is_rejected_before_parsing(self):
        events = []
        async def unused_app(_scope, _receive, _send):
            raise AssertionError("Oversized request reached the application")
        async def unused_receive():
            raise AssertionError("Oversized request body should be rejected from its header")
        async def capture_send(event):
            events.append(event)

        middleware = RequestBodyLimit(unused_app, max_bytes=5, upload_max_bytes=10)
        scope = {"type": "http", "path": "/scans/upload", "headers": [(b"content-length", b"11")]}
        run_immediate(middleware(scope, unused_receive, capture_send))
        self.assertEqual(events[0]["status"], 413)

    def test_upload_chunked_body_is_bounded(self):
        events = []
        async def app_reads_body(_scope, receive, _send):
            await receive()
        async def receive_body():
            return {"type": "http.request", "body": b"123456", "more_body": False}
        async def capture_send(event):
            events.append(event)

        middleware = RequestBodyLimit(app_reads_body, max_bytes=5, upload_max_bytes=5)
        scope = {"type": "http", "path": "/scans/upload", "headers": []}
        run_immediate(middleware(scope, receive_body, capture_send))
        self.assertEqual(events[0]["status"], 413)

    def test_upload_scan_and_history_retrieval(self):
        async def immediate(func, *args, **kwargs):
            return func(*args, **kwargs)
        with patch("sentinel.api.run_in_threadpool", new=immediate):
            result = run_immediate(scan_upload(FakeUpload(), "0", False, '{"unique_columns":["id"]}'))
        checks = {finding["check_id"] for finding in result["findings"]}
        self.assertIn("duplicate_key", checks)
        self.assertEqual(scan(result["scan_id"])["scan_id"], result["scan_id"])

    def test_rejects_unlisted_database_host_before_connecting(self):
        settings.postgres_allowed_hosts = "approved.example"
        with self.assertRaisesRegex(AnalysisError, "allowlist"):
            read_postgres("postgresql+psycopg://user:secret@attacker.example/db", "customers")


if __name__ == "__main__":
    unittest.main()
