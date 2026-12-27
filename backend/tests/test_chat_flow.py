"""A chat turn from question to stored messages, with a scripted model and a real database."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import config
import database
import models  # noqa: F401  (registers every table)
from agent import chat_agent
from kosong.chat_provider import APIStatusError, TokenUsage
from kosong.message import Message as ModelMessage, TextPart, ThinkPart, ToolCall
from kosong.tooling import CallableTool2, ToolOk, ToolReturnValue
from models.message import Message
from models.project import Project
from models.session import Session
from models.user import User
from pydantic import BaseModel
from routes import chat_routes, session_routes
from services import context_window
from utils.i18n import set_language


class LookupParams(BaseModel):
    query: str = ""


class LookupTool(CallableTool2[LookupParams]):
    """Stands in for the source search: every call yields one new citation."""

    name: str = "query_knowledge_base"
    description: str = "search"
    params: type[LookupParams] = LookupParams

    def __init__(self, citation_state=None):
        super().__init__()
        self.state = citation_state

    async def __call__(self, params: LookupParams) -> ToolReturnValue:
        number = self.state.citation_counter
        self.state.citation_counter += 1
        self.state.citations_map[f"citation_{number}"] = {"type": "segment", "segment_id": f"s{number}", "file_name": "a.pdf"}
        return ToolOk(output=f"[citation_{number}] bulunan metin")


def lookup() -> list:
    return [ToolCall(id="call", function=ToolCall.FunctionBody(name="query_knowledge_base", arguments="{}"))]


class ScriptedModel:
    """Answers each request with the next entry: message parts, an exception, or "hang"."""

    name, model_name, thinking_effort = "scripted", "m", None

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[list[ModelMessage]] = []
        self.cancelled = False

    def with_generation_kwargs(self, **_kwargs):
        return self

    async def generate(self, _system_prompt, _tools, history):
        self.requests.append(list(history))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        model = self

        class Stream:
            id = "1"
            usage = TokenUsage(input_other=100, output=20)

            async def __aiter__(self):
                for part in answer:
                    if part == "hang":
                        try:
                            await asyncio.sleep(30)
                        except asyncio.CancelledError:
                            model.cancelled = True
                            raise
                    elif isinstance(part, Exception):
                        raise part
                    else:
                        yield part

        return Stream()


class ChatFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(folder.name) / 'test.db'}")
        self.addAsyncCleanup(engine.dispose)
        async with engine.begin() as connection:
            await connection.run_sync(database.Base.metadata.create_all)
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        context_window._facts.clear()
        context_window._loaded = True
        self.addCleanup(context_window._facts.clear)
        set_language("tr")

        async def provider_config():
            return "key", "http://model", "m", "openai"

        async def ignore(**_kwargs):
            return None

        for patcher in (
            mock.patch.object(database, "AsyncSessionLocal", self.sessions),
            mock.patch.object(config, "resolve_llm_provider_config", provider_config),
            mock.patch.object(chat_agent, "record_model_usage", ignore),
            mock.patch.object(chat_agent, "QueryKnowledgeBaseTool", LookupTool),
            mock.patch.object(context_window, "_store_learned", mock.AsyncMock()),
            mock.patch.dict(config._cache, {"llm_model": "m", "llm_context_window": ""}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        async with self.sessions() as db:
            db.add(User(id="u", username="u", password_hash="x"))
            db.add(Project(id="p", name="P", owner_user_id="u"))
            db.add(Session(id="s", project_id="p", title="S"))
            await db.commit()

    def stream(self, model, question_id, question):
        patcher = mock.patch.object(chat_agent, "create_llm_chat_provider", return_value=model)
        patcher.start()
        self.addCleanup(patcher.stop)
        return chat_routes._agent_sse("s", "p", "u", question, question_id, [], output_language="Turkish")

    async def save_question(self, text) -> str:
        async with self.sessions() as db:
            message = Message(session_id="s", role="user", content=text)
            db.add(message)
            await db.commit()
            return message.id

    async def ask(self, model, question="Soru"):
        question_id = await self.save_question(question)
        events = []
        async for chunk in self.stream(model, question_id, question):
            if chunk.startswith("data: "):
                events.append(json.loads(chunk[6:]))
        return question_id, events

    async def rows(self):
        async with self.sessions() as db:
            result = await db.execute(select(Message).where(Message.deleted_at.is_(None)).order_by(Message.created_at))
            return list(result.scalars())

    async def test_an_answer_is_stored_in_order_and_the_question_is_sent_once(self):
        model = ScriptedModel(lookup(), [TextPart(text="Cevap [citation_0].")], [TextPart(text="İkinci cevap")])
        question_id, events = await self.ask(model)
        self.assertEqual([e["type"] for e in events if e["type"] not in ("text", "citation_ref")],
                         ["user_message", "start", "tool_executing", "citations", "done", "message_ids"])
        self.assertEqual(events[0]["user_message_id"], question_id)
        self.assertFalse(any("conversation_history" in e for e in events), "the transcript was sent to the browser")
        rows = await self.rows()
        self.assertEqual([r.role for r in rows], ["user", "assistant", "tool", "assistant"])
        self.assertEqual(events[-1]["assistant_message_id"], rows[-1].id)
        self.assertEqual([m.role for m in model.requests[0]], ["user"])

        await self.ask(model, "İkinci soru")
        self.assertEqual([m.extract_text() for m in model.requests[2] if m.role == "user"], ["Soru", "İkinci soru"])
        async with self.sessions() as db:
            chat = await db.get(Session, "s")
            self.assertEqual((chat.message_count, chat.citation_counter), (6, 1))

    async def test_a_failure_is_stored_with_the_text_already_written(self):
        model = ScriptedModel([TextPart(text="Yarım cevap [cita"), APIStatusError(500, "secret address")], [TextPart(text="Tamam")])
        _, events = await self.ask(model)
        error = next(e for e in events if e["type"] == "error")
        self.assertTrue(error["has_partial"])
        self.assertNotIn("secret", json.dumps(events))
        answer = (await self.rows())[-1]
        self.assertEqual((answer.content, answer._error), ("Yarım cevap", error["message"]))
        self.assertEqual(events[-1]["type"], "message_ids")

        shown = await session_routes._process_messages_citations([session_routes._full_message(m) for m in await self.rows()], None)
        self.assertEqual(shown[-1]["error"], error["message"])
        await self.ask(model, "Devam")
        self.assertIn("interrupted by an error", model.requests[-1][1].extract_text())

    async def test_stopping_ends_the_model_call_and_keeps_text_and_sources(self):
        model = ScriptedModel(lookup(), [TextPart(text="İlk cümle [citation_0] ve devamı "), "hang"])
        stream = self.stream(model, await self.save_question("Soru"), "Soru")
        async for chunk in stream:
            if "devamı" in chunk:
                break
        await stream.aclose()
        await asyncio.gather(*chat_routes._background_tasks)
        self.assertTrue(model.cancelled)
        rows = await self.rows()
        self.assertEqual([r.role for r in rows], ["user", "assistant", "tool", "assistant"])
        self.assertTrue(rows[-1].content.startswith("İlk cümle [citation_0] ve devamı"))
        self.assertIn("Oluşturma durduruldu", rows[-1].content)
        self.assertIsNone(rows[-1]._error)

    async def test_a_silent_model_is_announced_to_the_browser(self):
        with mock.patch.object(chat_routes, "HEARTBEAT_SECONDS", 0.02):
            stream = self.stream(ScriptedModel(["hang"]), await self.save_question("Soru"), "Soru")
            async for chunk in stream:
                if chunk.startswith(":"):
                    break
            await stream.aclose()
        await asyncio.gather(*chat_routes._background_tasks)

    async def test_a_model_that_only_thinks_is_asked_for_its_answer(self):
        model = ScriptedModel([ThinkPart(think="hmm")], [TextPart(text="Cevap")])
        _, events = await self.ask(model)
        self.assertIn("done", [e["type"] for e in events])
        self.assertIn("no visible text", model.requests[1][-1].extract_text())
        _, events = await self.ask(ScriptedModel([ThinkPart(think="a")], [ThinkPart(think="b")]))
        self.assertIn("error", [e["type"] for e in events])

    async def test_a_long_chat_is_condensed_at_the_right_message(self):
        async with self.sessions() as db:
            for number in range(8):
                for role, content in (("user", f"soru {number}"), ("assistant", f"cevap {number} " * 60)):
                    db.add(Message(session_id="s", role=role, content=content))
                    await db.flush()
                if number == 2:
                    # Dropped while loading (its call is missing); it must not shift the boundary.
                    db.add(Message(session_id="s", role="tool", content="yetim", tool_calls='{"tool_call_id": "x"}'))
                    await db.flush()
            (await db.get(Session, "s")).last_total_tokens = 95_000
            await db.commit()
        model = ScriptedModel([TextPart(text="ÖZET")], [TextPart(text="Cevap")])
        _, events = await self.ask(model, "yeni soru")
        self.assertIn("compact_done", [e["type"] for e in events])
        sent = [m.extract_text() for m in model.requests[1]]
        self.assertIn("ÖZET", sent[0])
        self.assertEqual([t for t in sent if t.startswith("soru")], ["soru 3", "soru 4", "soru 5", "soru 6", "soru 7"])
        self.assertEqual(sent[-1], "yeni soru")
        async with self.sessions() as db:
            chat = await db.get(Session, "s")
            boundary = await db.get(Message, chat.compact_message_id)
            self.assertEqual(boundary.content, "yetim")  # the row right before "soru 3"

    async def test_a_chat_too_long_for_the_model_is_still_answered(self):
        async with self.sessions() as db:
            for number in range(5):
                db.add(Message(session_id="s", role="user", content=f"soru {number}"))
                await db.flush()
                db.add(Message(session_id="s", role="assistant", content="uzun cevap " * 900))
                await db.flush()
            await db.commit()
        refusal = APIStatusError(400, "request (17086 tokens) exceeds the available context size (16384 tokens), try increasing it")
        model = ScriptedModel(refusal, [TextPart(text="Cevap")])
        _, events = await self.ask(model, "yeni soru")
        self.assertIn("done", [e["type"] for e in events])
        self.assertLess(len(model.requests[1]), len(model.requests[0]))
        self.assertEqual(model.requests[1][-1].extract_text(), "yeni soru")

    async def test_a_new_chat_reuses_the_empty_one(self):
        user = User(id="u", username="u")
        async with self.sessions() as db:
            db.add(Session(id="empty", project_id="p", title="eski"))
            await db.commit()
            first = await session_routes.create_session("p", session_routes.SessionCreate(title="x"), db, user)
            again = await session_routes.create_session("p", session_routes.SessionCreate(title="x"), db, user)
            self.assertTrue(first["reused"] and again["reused"])
            self.assertEqual(first["id"], again["id"])
            left = (await db.execute(select(Session.id))).scalars().all()
            self.assertEqual(list(left), [first["id"]])
        async with self.sessions() as db:
            db.add(Message(session_id=first["id"], role="user", content="x"))
            await db.commit()
            other = await session_routes.create_session("p", session_routes.SessionCreate(title="x"), db, user)
            self.assertNotEqual(other["id"], first["id"])


if __name__ == "__main__":
    unittest.main()
