"""Findings #114-#119: file names, compressed answers, web PDFs, cancelled parsers, note search, frames."""

import asyncio
import gzip
import io
import os
import re
import tempfile
import threading
import time
import tracemalloc
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
from fastapi import UploadFile
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import database
import models  # noqa: F401
import paths
from models.feature import Feature
from models.project import Project
from models.user import User
from routes import file_routes
from services import project_search
from services import searxng_client as sx
from services.local_queue import LocalTaskQueue
from workers.parsers import isolation, pdf_limits

REPO = Path(__file__).resolve().parents[2]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _write_pid_and_wait(path: str) -> None:
    Path(path).write_text(str(os.getpid()))
    time.sleep(60)


class FileNames(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name).resolve()
        self.uploads = self.data / "uploads"
        (self.uploads / "p").mkdir(parents=True)
        (self.data / "admin_password.txt").write_text("gizli")
        for name, value in (("get_data_dir", self.data), ("get_upload_dir", self.uploads)):
            patcher = mock.patch.object(paths, name, lambda value=value: value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_stored_path_cannot_leave_its_folder(self):
        for stored in (
            r"uploads/p/..\..\admin_password.txt",
            "uploads/p/../../admin_password.txt",
            f"{self.uploads}/p/..\\..\\admin_password.txt",
            r"C:\eski\local-notebook-data\uploads\..\admin_password.txt",
        ):
            with self.assertLogs("paths", "WARNING"):
                resolved = Path(paths.resolve_stored_path(stored, "p", "x.txt"))
            self.assertFalse(resolved.exists(), stored)
            self.assertTrue(str(resolved).startswith(str(self.uploads)), stored)

    def test_a_file_whose_name_holds_backslashes_is_still_found(self):
        name = r"..\..\admin_password.txt"
        (self.uploads / "p" / name).write_text("yüklenen")
        for stored in (f"uploads/p/{name}", f"{self.uploads}/p/{name}"):
            self.assertEqual(Path(paths.resolve_stored_path(stored, "p", name)).read_text(), "yüklenen")

    def test_paths_from_windows_and_moved_folders_still_work(self):
        (self.uploads / "p" / "kitap.pdf").write_text("x")
        expected = str(self.uploads / "p" / "kitap.pdf")
        for stored in ("uploads/p/kitap.pdf", r"uploads\p\kitap.pdf", "/eski/local-notebook-data/uploads/p/kitap.pdf"):
            self.assertEqual(paths.resolve_stored_path(stored, "p", "kitap.pdf"), expected, stored)

    async def test_an_upload_keeps_only_the_last_part_of_its_name(self):
        engine = create_async_engine(f"sqlite+aiosqlite:///{self.data / 'test.db'}")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(database.Base.metadata.create_all)
        user = User(id="u", username="u", password_hash="x")
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None)))
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            db.add_all([User(id="u", username="u", password_hash="x"), Project(id="p", name="P", owner_user_id="u")])
            await db.commit()
            with mock.patch.object(file_routes, "UPLOAD_DIR", self.uploads):
                for sent, kept in ((r"..\..\admin_password.txt", "admin_password.txt"), (r"C:\belge\Not.txt", "Not.txt")):
                    upload = UploadFile(io.BytesIO(sent.encode()), filename=sent)
                    saved = await file_routes.upload_file("p", upload, request, None, db, user)
                    self.assertEqual(saved.file_name, kept)
                    self.assertTrue((self.uploads / "p" / kept).is_file())
        self.assertEqual((self.data / "admin_password.txt").read_text(), "gizli")


class CompressedAnswers(unittest.IsolatedAsyncioTestCase):
    async def fetch(self, body, encoding, limit=1024 * 1024):
        headers = {"content-encoding": encoding} if encoding else {}

        async def stream():
            for start in range(0, len(body), 1000):
                yield body[start:start + 1000]

        transport = httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, content=stream()))
        async with httpx.AsyncClient(transport=transport) as client:
            return (await sx._download(client, "https://example.com/", limit))[1]

    async def test_ordinary_answers_arrive_unchanged(self):
        raw = zlib.compressobj(wbits=-15)
        for text in (b"", b"kisa", os.urandom(200_000), b"a" * 700_001, b"tekrar eden metin " * 30_000):
            raw = zlib.compressobj(wbits=-15)
            half = len(text) // 2
            for encoding, body in (
                (None, text), ("identity", text), ("gzip", gzip.compress(text)), ("x-gzip", gzip.compress(text)),
                ("deflate", zlib.compress(text)), ("deflate", raw.compress(text) + raw.flush()),
                ("gzip", gzip.compress(text[:half]) + gzip.compress(text[half:])),
                ("gzip", gzip.compress(text) + b"\0" * 20),
            ):
                self.assertEqual(await self.fetch(body, encoding), text, (encoding, len(text)))

    async def test_an_answer_that_grows_too_much_is_stopped_early(self):
        bomb = gzip.compress(b"\0" * 200_000_000)
        tracemalloc.start()
        try:
            with self.assertRaises(sx.SearxngError):
                await self.fetch(bomb, "gzip")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 20_000_000)

    async def test_layers_and_unreadable_data_are_refused(self):
        for encoding, body in (("gzip, gzip", gzip.compress(gzip.compress(b"x"))), ("br", b"x"), ("gzip", b"bozuk veri"),
                               ("deflate", b"\xff\xff\xff\xff")):
            with self.assertRaises(sx.SearxngError, msg=encoding):
                await self.fetch(body, encoding)


@unittest.skipUnless(os.name == "posix", "the child process is used on macOS and Linux")
class ParserProcesses(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pid_file = Path(folder.name) / "pid"

    async def child_pid(self) -> int:
        for _ in range(200):
            if self.pid_file.exists() and self.pid_file.read_text():
                return int(self.pid_file.read_text())
            await asyncio.sleep(0.05)
        self.fail("the child process did not start")

    async def test_cancelling_the_caller_ends_the_process(self):
        task = asyncio.create_task(isolation.run_isolated_async(_write_pid_and_wait, str(self.pid_file)))
        pid = await self.child_pid()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(_alive(pid))

    async def test_a_cancelled_job_frees_its_place_only_after_its_process_ended(self):
        seen = []

        async def parse(ctx):
            await isolation.run_isolated_async(_write_pid_and_wait, str(self.pid_file))

        async def following(ctx):
            seen.append(_alive(int(self.pid_file.read_text())))

        queue = LocalTaskQueue([parse, following], max_jobs=1)
        job = await queue.enqueue_job("parse")
        await self.child_pid()
        after = await queue.enqueue_job("following")
        self.assertTrue(queue.cancel_job(job.job_id))
        await queue.wait_job(after.job_id, timeout=20)
        self.assertEqual(seen, [False])

    async def test_results_and_errors_come_back(self):
        self.assertEqual(await isolation.run_isolated_async(len, "abc"), 3)
        with self.assertRaises(ValueError):
            await isolation.run_isolated_async(int, "sayı değil")

    async def test_a_pdf_from_the_web_is_read_in_the_child_process(self):
        import pymupdf

        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "kaynak metni")
        data = document.tobytes()
        with mock.patch.object(pdf_limits, "extract_plain_text", side_effect=AssertionError("read in the backend")):
            text = await pdf_limits.web_pdf_text(data, max_pages=5, max_chars=1000)
        self.assertIn("kaynak metni", text)
        self.assertEqual(await pdf_limits.web_pdf_text(b"bozuk", max_pages=5, max_chars=1000), "")
        with mock.patch.object(isolation, "run_isolated", side_effect=isolation.ParserLimitExceeded("bellek")):
            self.assertEqual(await pdf_limits.web_pdf_text(data, max_pages=5, max_chars=1000), "")


class NoteSearch(unittest.IsolatedAsyncioTestCase):
    async def test_matching_runs_outside_the_event_loop(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(folder.name) / 'test.db'}")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(database.Base.metadata.create_all)
        threads = []
        original = project_search.make_snippet

        def spy(*args):
            threads.append(threading.current_thread())
            return original(*args)

        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            db.add_all([
                Project(id="p", name="P"),
                Feature(id="n", project_id="p", feature_type="note", status="completed", title="Not",
                        blocks_json='[{"type": "text", "content": "Mâverdî imameti anlatır"}]'),
            ])
            await db.commit()
            with mock.patch.object(project_search, "make_snippet", spy):
                found = await project_search.search_features(db, "p", "maverdi")
        self.assertEqual(found["features"][0]["snippets"][0]["ranges"], [[0, 7]])
        self.assertTrue(threads)
        self.assertNotIn(threading.main_thread(), threads)

    def test_a_word_repeated_a_million_times_is_quick(self):
        text = "Mâverdî " * 1_000_000
        started = time.perf_counter()
        snippet = project_search.make_snippet(text, ["maverdi"])
        self.assertLess(time.perf_counter() - started, 5)
        self.assertEqual(snippet["ranges"][0], [0, 7])


class Frames(unittest.TestCase):
    def test_both_web_servers_forbid_foreign_frames(self):
        nginx = (REPO / "frontend" / "nginx.conf").read_text(encoding="utf-8")
        vite = (REPO / "frontend" / "vite.config.ts").read_text(encoding="utf-8")
        for text in (nginx, vite):
            self.assertIn("frame-ancestors 'self'", text)
            self.assertIn("X-Frame-Options", text)
        # A location with its own add_header would lose the inherited ones.
        locations = nginx[nginx.index("location"):]
        self.assertIsNone(re.search(r"^\s*add_header", locations, re.MULTILINE))


if __name__ == "__main__":
    unittest.main()
