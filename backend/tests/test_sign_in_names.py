"""User names in any case, and the terminal command for a forgotten password."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import database
import models  # noqa: F401
from dependencies.auth import hash_password, issue_tokens, decode_token, start_session, token_matches_user, verify_password
from models.user import User
from routes import admin_routes
from schemas.admin import AdminPasswordReset, AdminUserCreate
from scripts import reset_password
from utils.login_throttle import LoginThrottle
from utils.usernames import find_user, username_key


class SignInNames(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.folder / 'test.db'}")
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(database.Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions() as db:
            db.add_all([
                User(id="a", username="admin", password_hash=hash_password("eski-parola"), role="admin"),
                User(id="b", username="İsmail", password_hash=hash_password("x-parola")),
            ])
            await db.commit()

    async def find(self, name):
        async with self.sessions() as db:
            user = await find_user(db, name)
            return user.id if user else None

    async def test_upper_and_lower_case_mean_the_same_account(self):
        for name in ("admin", "Admin", "ADMIN", "ADMİN", " admin "):
            self.assertEqual(await self.find(name), "a", name)
        for name in ("İsmail", "ismail", "Ismail", "İSMAİL"):
            self.assertEqual(await self.find(name), "b", name)
        self.assertIsNone(await self.find("adm"))
        self.assertIsNone(await self.find(""))

    async def test_an_exact_name_wins_and_a_doubtful_one_is_refused(self):
        async with self.sessions() as db:  # two such accounts may exist from earlier versions
            db.add(User(id="c", username="Admin", password_hash="x"))
            await db.commit()
        self.assertEqual(await self.find("Admin"), "c")
        self.assertEqual(await self.find("admin"), "a")
        self.assertIsNone(await self.find("ADMIN"))

    async def test_a_new_account_cannot_differ_in_case_only(self):
        async with self.sessions() as db:
            with self.assertRaises(HTTPException) as refused:
                await admin_routes.create_user(AdminUserCreate(username="Admin", password="parola1"), db, None)
        self.assertEqual(refused.exception.status_code, 409)

    async def test_a_password_bcrypt_cannot_store_gets_a_clear_answer(self):
        async with self.sessions() as db:
            with self.assertRaises(HTTPException) as refused:
                await admin_routes.reset_user_password("a", AdminPasswordReset(new_password="ş" * 40), db, None)
        self.assertEqual(refused.exception.status_code, 422)

    def test_other_spellings_do_not_get_extra_attempts(self):
        throttle = LoginThrottle(max_failures=3)
        for name in ("admin", "ADMIN", "ADMİN"):
            throttle.begin_attempt("1.1.1.1", name)
        self.assertGreater(throttle.begin_attempt("1.1.1.1", "Admin")[0], 0)
        self.assertEqual(username_key("ADMİN"), "admin")

    async def run_reset(self, name, answers):
        output = io.StringIO()
        replies = iter(answers)
        with mock.patch.object(database, "AsyncSessionLocal", self.sessions), \
                mock.patch.object(database, "engine", self.engine), \
                mock.patch.dict("os.environ", {"LOCAL_NOTEBOOK_DATA_DIR": str(self.folder), "LC_ALL": "tr_TR.UTF-8"}), \
                contextlib.redirect_stdout(output):
            code = await reset_password.reset(name, lambda prompt: next(replies))
        return code, output.getvalue()

    async def test_the_command_sets_the_password_and_ends_open_sessions(self):
        async with self.sessions() as db:
            user = await db.get(User, "a")
            old = decode_token(issue_tokens(user, await start_session(db, user))["access_token"])
        (self.folder / "admin_password.txt").write_text("ilk")
        code, output = await self.run_reset("Admin", ["yeni-parola", "yeni-parola"])
        self.assertEqual(code, 0)
        self.assertNotIn("yeni-parola", output)
        self.assertIn("admin_password.txt", output)
        async with self.sessions() as db:
            user = await db.get(User, "a")
            self.assertTrue(verify_password("yeni-parola", user.password_hash))
            self.assertFalse(token_matches_user(old, user))
            self.assertTrue(verify_password("x-parola", (await db.get(User, "b")).password_hash))

    async def test_the_command_changes_nothing_without_a_usable_password(self):
        code, output = await self.run_reset("admin", ["kisa", "ş" * 40, "bir-parola", "baska-parola"])
        self.assertEqual(code, 1)
        self.assertIn("aynı değil", output)
        code, output = await self.run_reset("yok", [])
        self.assertEqual(code, 1)
        self.assertIn("admin", output)
        async with self.sessions() as db:
            self.assertTrue(verify_password("eski-parola", (await db.get(User, "a")).password_hash))


if __name__ == "__main__":
    unittest.main()
