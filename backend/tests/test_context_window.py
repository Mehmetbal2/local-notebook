"""Requests are kept inside the model's context window, and recovered when the server refuses them."""

import json
import unittest
from unittest.mock import patch

import config
from kosong.chat_provider import APIEmptyResponseError, APIStatusError, TokenUsage
from kosong.message import Message, TextPart, ThinkPart, ToolCall
from kosong.tooling.simple import SimpleToolset
from services import context_window as window
from services import resilient_step as guard
from utils.errors import error_kind


def call(call_id: str) -> ToolCall:
    return ToolCall(id=call_id, function=ToolCall.FunctionBody(name="query", arguments="{}"))


def turn(number: int, passage: str = "bölüm " * 400) -> list[Message]:
    return [
        Message(role="user", content=f"soru {number}"),
        Message(role="assistant", content=[ThinkPart(think="düşünce " * 100)], tool_calls=[call(f"c{number}")]),
        Message(role="tool", content=passage, tool_call_id=f"c{number}"),
        Message(role="assistant", content=f"cevap {number}"),
    ]


def total(messages) -> int:
    return sum(window.message_tokens(message) for message in messages)


class ContextLimitMessages(unittest.TestCase):
    CASES = {
        "request (17086 tokens) exceeds the available context size (16384 tokens), try increasing it": (16384, 17086),
        "This model's maximum context length is 16385 tokens. However, your messages resulted in 17000 tokens.": (16385, 17000),
        "This model's maximum context length is 65536 tokens. However, you requested 70000 tokens (61808 in the messages, 8192 in the completion).": (65536, 61808),
        "'max_tokens' is too large: 8192. This model's maximum context length is 16384 tokens and your request has 12000 input tokens": (16384, 12000),
        "prompt is too long: 210000 tokens > 200000 maximum": (200000, 210000),
        "input length and `max_tokens` exceed context limit: 195000 + 8192 > 200000": (200000, None),
        "The input token count (1200000) exceeds the maximum number of tokens allowed (1048576).": (1048576, 1200000),
        "Range of input length should be [1, 30720]": (30720, None),
        "the model is loaded with context length of only 4096 tokens": (4096, None),
    }

    def test_limits_are_read_from_real_messages(self):
        for text, expected in self.CASES.items():
            with self.subTest(text):
                self.assertEqual(window.parse_context_limit(text), expected)
                self.assertEqual(error_kind(APIStatusError(400, text)), "context")

    def test_other_errors_state_no_limit(self):
        self.assertEqual(window.parse_context_limit("model not found"), (None, None))
        self.assertEqual(error_kind(APIStatusError(400, "model not found")), "bad_request")


class FitHistory(unittest.TestCase):
    def test_a_request_that_fits_is_left_alone(self):
        history = turn(1) + [Message(role="user", content="son soru")]
        fitted = window.fit_history(history, 10_000)
        self.assertEqual(len(fitted), len(history))
        self.assertTrue(all(a is b for a, b in zip(fitted, history)))
        self.assertEqual(len(window.fit_history(history, None)), len(history))

    def test_earlier_tool_results_are_shortened_before_turns_are_dropped(self):
        history = [m for n in range(3) for m in turn(n)] + [Message(role="user", content="son soru")]
        original = total(history)
        fitted = window.fit_history(history, original // 3)
        self.assertLessEqual(total(fitted), original // 3)
        self.assertEqual([m.extract_text() for m in fitted if m.role == "user"],
                         ["soru 0", "soru 1", "soru 2", "son soru"])
        self.assertEqual(total(history), original, "the caller's history was changed")

    def test_oldest_turns_go_first_and_tool_calls_keep_their_results(self):
        history = [m for n in range(8) for m in turn(n)] + [Message(role="user", content="son soru")]
        fitted = window.fit_history(history, 900)
        self.assertLessEqual(total(fitted), 900)
        self.assertEqual(fitted[-1].extract_text(), "son soru")
        self.assertEqual(fitted[0].role, "user")
        self.assertNotIn("soru 0", [m.extract_text() for m in fitted])
        calls = [c.id for m in fitted for c in m.tool_calls or []]
        self.assertEqual(calls, [m.tool_call_id for m in fitted if m.role == "tool"])

    def test_current_results_are_cut_evenly_and_the_question_is_kept(self):
        question = Message(role="user", content="soru " * 50)
        history = [question,
                   Message(role="assistant", content=[], tool_calls=[call("a"), call("b")]),
                   Message(role="tool", content="kısa sonuç", tool_call_id="a"),
                   Message(role="tool", content="uzun sonuç " * 3000, tool_call_id="b"),
                   Message(role="user", content=f"{window.SYSTEM_NOTICE_PREFIX} answer now")]
        fitted = window.fit_history(history, 2500)
        self.assertLessEqual(total(fitted), 2500)
        self.assertIs(fitted[0], question)
        self.assertEqual(fitted[2].extract_text(), "kısa sonuç")
        self.assertIn("shortened", fitted[3].extract_text())
        self.assertGreater(total(fitted), 1800, "more was cut than needed")

    def test_the_summary_of_a_condensed_chat_outlives_old_turns(self):
        history = [Message(role="user", content=f"{window.SUMMARY_PREFIX}\nözet"),
                   Message(role="assistant", content="Understood."),
                   *turn(1), *turn(2), Message(role="user", content="son soru")]
        fitted = window.fit_history(history, 60)
        self.assertIn("özet", fitted[0].extract_text())
        self.assertEqual(fitted[-1].extract_text(), "son soru")

    def test_answer_size_shrinks_with_a_small_window(self):
        budget = window.plan_budget(16384, fixed=3000, max_output=8192)
        self.assertEqual(budget.max_output, 4096)
        self.assertLess(budget.history + 3000 + 4096, 16384)
        self.assertEqual(window.plan_budget(None, 3000, 8192).max_output, 8192)
        self.assertEqual(window.plan_budget(200_000, 3000, 8192).max_output, 8192)


class FakeServer:
    """A model that counts tokens like the estimate and has a real limit."""

    name, model_name, thinking_effort = "fake", "m", None

    def __init__(self, limit=None, message=None, failures=(), usage=None):
        self.limit, self.message, self.failures, self.usage = limit, message, list(failures), usage
        self.requests: list[tuple[int, int]] = []
        self.max_tokens = None

    def with_generation_kwargs(self, **kwargs):
        self.max_tokens = kwargs.get("max_tokens", self.max_tokens)
        return self

    async def generate(self, system_prompt, tools, history):
        size = window.fixed_tokens(system_prompt, tools) + total(history)
        self.requests.append((size, self.max_tokens))
        if self.failures:
            raise self.failures.pop(0)
        if self.limit and size > self.limit:
            raise APIStatusError(400, (self.message or "request ({size} tokens) exceeds the available context size ({limit} tokens)").format(size=size, limit=self.limit))
        usage = self.usage

        class Stream:
            id = "1"

            def __init__(self):
                self.usage = usage

            async def __aiter__(self):
                yield TextPart(text="cevap")

        return Stream()


class ResilientStep(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        window._facts.clear()
        window._loaded = True
        self.stored = {}

        async def store():
            self.stored = {k: f.limit for k, f in window._facts.items()}

        patchers = [patch.object(window, "_store_learned", store),
                    patch.object(guard, "BACKGROUND_WAITS", (0, 0)),
                    patch.object(guard, "INTERACTIVE_WAITS", (0,)),
                    patch.dict(config._cache, {"llm_model": "m", "llm_context_window": ""})]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(window._facts.clear)

    async def step(self, server, history, **kwargs):
        return await guard.resilient_step(
            chat_provider=server, base_url="http://x", model="m", system_prompt="sistem",
            toolset=SimpleToolset([]), history=history, max_output=8192, **kwargs)

    def long_chat(self):
        return [m for n in range(12) for m in turn(n)] + [Message(role="user", content="son soru")]

    async def test_a_refused_request_is_shortened_and_the_limit_is_remembered(self):
        server = FakeServer(limit=4000)
        result = await self.step(server, self.long_chat())
        self.assertEqual(result.message.extract_text(), "cevap")
        self.assertEqual(len(server.requests), 2)
        self.assertEqual(self.stored, {"http://x|m": 4000})
        await self.step(server, self.long_chat())
        self.assertEqual(len(server.requests), 3, "the learned limit was not used")
        self.assertEqual(server.requests[-1][1], 1000, "the answer size was not reduced")

    async def test_a_limit_without_numbers_is_found_by_trying(self):
        server = FakeServer(limit=9000, message="input is too long")
        result = await self.step(server, self.long_chat())
        self.assertEqual(result.message.extract_text(), "cevap")
        self.assertEqual(self.stored, {})

    async def test_a_question_that_can_never_fit_reports_the_error(self):
        server = FakeServer(limit=1000)
        with self.assertRaises(APIStatusError):
            await self.step(server, [Message(role="user", content="uzun soru " * 5000)])
        self.assertLessEqual(len(server.requests), guard.MAX_CONTEXT_RETRIES + 1)

    async def test_the_window_from_settings_is_used_before_the_first_request(self):
        with patch.dict(config._cache, {"llm_context_window": "4000"}):
            server = FakeServer(limit=4000)
            await self.step(server, self.long_chat())
        self.assertEqual(len(server.requests), 1)

    async def test_empty_answers_and_busy_servers_are_asked_again(self):
        server = FakeServer(failures=[APIEmptyResponseError("empty"), APIStatusError(429, "busy")])
        result = await self.step(server, [Message(role="user", content="soru")], interactive=True)
        self.assertEqual(result.message.extract_text(), "cevap")
        with self.assertRaises(APIEmptyResponseError):
            await self.step(FakeServer(failures=[APIEmptyResponseError("e")] * 3),
                            [Message(role="user", content="soru")])

    async def test_wrong_keys_are_not_retried(self):
        server = FakeServer(failures=[APIStatusError(401, "bad key")] * 2)
        with self.assertRaises(APIStatusError):
            await self.step(server, [Message(role="user", content="soru")])
        self.assertEqual(len(server.requests), 1)

    async def test_a_smaller_answer_limit_is_respected(self):
        refusal = APIStatusError(400, "Invalid max_tokens value, the valid range of max_tokens is [1, 4096]")
        server = FakeServer(failures=[refusal])
        await self.step(server, [Message(role="user", content="soru")])
        self.assertEqual([size for _, size in server.requests], [8192, 4096])

    async def test_nothing_is_retried_after_text_was_shown(self):
        class Breaks(FakeServer):
            async def generate(self, system_prompt, tools, history):
                self.requests.append((0, 0))

                class Stream:
                    id, usage = "1", None

                    async def __aiter__(self):
                        yield TextPart(text="yarım")
                        raise APIStatusError(429, "busy")

                return Stream()

        shown = []

        async def on_part(part):
            shown.append(part.text)

        server = Breaks()
        with self.assertRaises(APIStatusError):
            await self.step(server, [Message(role="user", content="soru")], on_message_part=on_part)
        self.assertEqual((shown, len(server.requests)), (["yarım"], 1))

    async def test_real_counts_correct_the_estimate(self):
        history = [Message(role="user", content="soru " * 500)]
        size = window.fixed_tokens("sistem", []) + total(history)
        await self.step(FakeServer(usage=TokenUsage(input_other=size * 2, output=1)), history)
        self.assertAlmostEqual(window.token_ratio("http://x", "m"), 2.0, places=1)


class LearnedLimits(unittest.IsolatedAsyncioTestCase):
    async def test_stored_limits_are_read_back_and_expire(self):
        import time

        self.addCleanup(window._facts.clear)
        for age, expected in ((10, 4000), (window.LEARNED_TTL_SECONDS + 10, None)):
            window._facts.clear()
            window._loaded = False
            stored = json.dumps({"http://x|m": {"limit": 4000, "at": time.time() - age}})
            with patch.dict(config._cache, {window.LEARNED_SETTING_KEY: stored, "llm_model": "m", "llm_context_window": ""}):
                self.assertEqual(await window.context_limit("http://x", "m"), expected)


if __name__ == "__main__":
    unittest.main()
