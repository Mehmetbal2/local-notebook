"""Uploads leave nothing behind when refused; model settings are checked and listed."""

import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import database
import models  # noqa: F401
from models.project import Project
from models.user import User
from routes import file_routes, settings_routes
from utils import errors
from utils.i18n import set_language


class Uploads(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.uploads = Path(folder.name) / "uploads"
        self.uploads.mkdir()
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(folder.name) / 'test.db'}")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(database.Base.metadata.create_all)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        for patcher in (
            mock.patch.object(file_routes, "UPLOAD_DIR", self.uploads),
            mock.patch.object(file_routes, "to_portable_path", str),
            mock.patch.object(file_routes, "_resolve_db_file_path", lambda db_file: Path(db_file.file_path)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.user = User(id="u", username="u", password_hash="x")
        async with self.sessions() as db:
            db.add_all([User(id="u", username="u", password_hash="x"), Project(id="p", name="P", owner_user_id="u")])
            await db.commit()
        set_language("tr")

    async def upload(self, name, data):
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None)))
        async with self.sessions() as db:
            return await file_routes.upload_file("p", UploadFile(io.BytesIO(data), filename=name), request, None, db, self.user)

    def stored(self):
        return sorted(path.name for path in self.uploads.rglob("*") if path.is_file())

    async def test_the_same_content_is_refused_and_leaves_no_file(self):
        await self.upload("a.txt", b"metin")
        with self.assertRaises(HTTPException) as refused:
            await self.upload("baska ad.txt", b"metin")
        self.assertEqual(refused.exception.status_code, 409)
        self.assertIn("a.txt", refused.exception.detail)
        await self.upload("a.txt", b"baska")
        self.assertEqual(self.stored(), ["a (2).txt", "a.txt"])

    async def test_an_interrupted_upload_leaves_no_file(self):
        class Broken(io.BytesIO):
            def read(self, size=-1):
                if self.tell() > 0:
                    raise ConnectionResetError
                return super().read(size)

        with mock.patch.object(file_routes, "UPLOAD_CHUNK_SIZE", 4), self.assertRaises(ConnectionResetError):
            await self._broken(Broken(b"%PDF-1.4 ..."))
        self.assertEqual(self.stored(), [])

    async def _broken(self, stream):
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None)))
        async with self.sessions() as db:
            await file_routes.upload_file("p", UploadFile(stream, filename="a.pdf"), request, None, db, self.user)

    async def test_names_are_cleaned_and_cannot_be_empty(self):
        stored = await self.upload("a.txt", b"metin")
        async with self.sessions() as db:
            changed = await file_routes.update_file(stored.id, file_routes.FileUpdateRequest(file_name="  Yeni \n ad.txt "), db, self.user)
            self.assertEqual(changed["file_name"], "Yeni ad.txt")
            with self.assertRaises(HTTPException):
                await file_routes.update_file(stored.id, file_routes.FileUpdateRequest(file_name="  "), db, self.user)


class ModelSettings(unittest.TestCase):
    def test_context_window_accepts_numbers_only(self):
        check = settings_routes._checked_context_window
        self.assertEqual(check("16.384"), "16384")
        self.assertEqual(check(" 32 768 "), "32768")
        self.assertIsNone(check(""))
        self.assertIsNone(check(None))
        for wrong in ("abc", "100", "-5", "9" * 12):
            with self.subTest(wrong), self.assertRaises(HTTPException):
                check(wrong)

    def test_model_lists_of_different_servers(self):
        listed = settings_routes._listed_models
        self.assertEqual(
            listed({"data": [{"id": "b", "max_model_len": 32768}, {"id": "a", "meta": {"n_ctx": 16384}}, {"id": ""}, 5]}),
            [{"id": "a", "context_window": 16384}, {"id": "b", "context_window": 32768}],
        )
        self.assertEqual(listed({"models": [{"name": "llama3"}]}), [{"id": "llama3", "context_window": None}])
        self.assertEqual(listed(["x"]), [{"id": "x", "context_window": None}])
        self.assertEqual(listed({"error": "no"}), [])


class ServiceErrors(unittest.TestCase):
    def test_the_failed_service_and_the_reason_are_named_without_details(self):
        set_language("tr")
        request = httpx.Request("POST", "http://10.0.0.5/v1?key=secret")
        cases = {
            "bağlanılamadı": httpx.ConnectError("http://10.0.0.5 refused", request=request),
            "zamanında": httpx.ReadTimeout("slow 10.0.0.5", request=request),
            "API anahtarı": httpx.HTTPStatusError("secret", request=request, response=httpx.Response(401, request=request)),
            "HTTP 404": httpx.HTTPStatusError("secret", request=request, response=httpx.Response(404, request=request)),
            "HTTP 500": httpx.HTTPStatusError("secret", request=request, response=httpx.Response(500, request=request)),
            "sunucu günlüğünde": ValueError("secret"),
        }
        for expected, error in cases.items():
            with self.subTest(expected):
                text = errors.service_error_text("embedding", error)
                self.assertTrue(text.startswith("Gömme servisi"))
                self.assertIn(expected, text)
                self.assertNotRegex(text, "secret|10\\.0\\.0")


if __name__ == "__main__":
    unittest.main()
