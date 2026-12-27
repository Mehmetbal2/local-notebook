"""Keeps model requests inside the model's context window.

The app talks to any OpenAI- or Anthropic-compatible server, and most of them do not say
how much text the model can read at once. A model with a small window (a local server
started with 16,384 tokens, for example) used to answer a long chat, or a question with
many source passages, with an error and no answer at all.

Two things solve that:

* the window is taken from Settings, or learned from the server's own error message the
  first time a request does not fit;
* `fit_history` shortens a request that would not fit, starting with what the answer
  needs least: earlier tool results, then the oldest turns, then the longest passages of
  the current turn.

Token counts are estimates. They are corrected with the real counts the server reports,
so they get closer after the first answer.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

import config
from kosong.message import Message, TextPart, ThinkPart

logger = logging.getLogger("service.context_window")

SUMMARY_PREFIX = "[Conversation context summary]"
SYSTEM_NOTICE_PREFIX = "[System notice]"
SHORTENED_NOTE = "\n[… shortened to fit the model's context window]"

# Room left for differences between the estimate and the server's own count.
SAFETY_MARGIN = 0.94
OLD_TOOL_RESULT_CHARS = 600
MIN_TOOL_RESULT_CHARS = 400
MIN_WINDOW, MAX_WINDOW = 512, 20_000_000
# The instructions and tool descriptions alone take about 4,000 tokens.
MIN_CONFIGURED_WINDOW = 8192

# A learned limit is asked for again after a while: the server may have been restarted
# with a larger window. Learning it again costs one quickly refused request.
LEARNED_TTL_SECONDS = 24 * 3600
LEARNED_SETTING_KEY = "llm_context_learned"


# ── Token estimates ─────────────────────────────────────────────────────────

def estimate_tokens(text: str) -> int:
    """Roughly how many tokens a text is, without a tokenizer (which would need a download).

    Models split English into pieces of about four letters, Turkish into shorter ones, Arabic
    into about two letters and Chinese into about one.
    """
    if not text:
        return 0
    ascii_chars = latin = other = wide = 0
    for char in text:
        code = ord(char)
        if code < 0x80:
            ascii_chars += 1
        elif code < 0x250 or 0x1E00 <= code < 0x1F00:
            latin += 1
        elif code >= 0x2E80:
            wide += 1
        else:
            other += 1
    return int(ascii_chars / 3.6 + latin / 1.3 + other / 1.8 + wide) + 1


def message_tokens(message: Message) -> int:
    total = 4
    for part in message.content:
        if isinstance(part, TextPart):
            total += estimate_tokens(part.text)
        elif isinstance(part, ThinkPart):
            total += estimate_tokens(part.think)
        else:
            total += 800  # images and other attachments
    for call in message.tool_calls or []:
        total += 8 + estimate_tokens(call.function.name) + estimate_tokens(call.function.arguments or "")
    return total


def fixed_tokens(system_prompt: str, tools: Sequence) -> int:
    """Tokens of the parts of a request that cannot be shortened."""
    total = estimate_tokens(system_prompt) + 8
    for tool in tools:
        schema = json.dumps(getattr(tool, "parameters", None) or {}, ensure_ascii=False)
        total += 8 + estimate_tokens(tool.name) + estimate_tokens(tool.description) + estimate_tokens(schema)
    return total


# ── What the server says about its limit ────────────────────────────────────

_NUMBER = r"(\d[\d,._]*\d|\d)"
_LIMIT_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"exceed(?:s|ed)? context limit\D*{_NUMBER}\s*\+\s*{_NUMBER}\s*>\s*{_NUMBER}",
    rf"tokens?\s*>\s*{_NUMBER}\s*maximum",
    rf"maximum number of tokens allowed\D{{0,5}}{_NUMBER}",
    rf"(?:maximum|max|available)?\s*context[\s_](?:length|size|window|limit)\D{{0,40}}?{_NUMBER}",
    rf"input length should be \[\d+,\s*{_NUMBER}\]",
    rf"(?:maximum|max)(?: input| prompt)? (?:length|tokens?)\D{{0,20}}?{_NUMBER}",
))
_REQUESTED_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"request \(\s*{_NUMBER} tokens",
    rf"prompt is too long:\s*{_NUMBER} tokens",
    rf"input token count \(?{_NUMBER}",
    rf"resulted in {_NUMBER} tokens",
    rf"\({_NUMBER} in the messages",
    rf"has {_NUMBER} input tokens",
    rf"requested {_NUMBER} tokens",
))


def _to_int(text: str) -> int | None:
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else None


def parse_context_limit(message: str) -> tuple[int | None, int | None]:
    """(window size, size of the refused request) as stated in a server's error message."""
    limit = requested = None
    for pattern in _LIMIT_PATTERNS:
        match = pattern.search(message)
        if match:
            value = _to_int(match.groups()[-1])
            if value and MIN_WINDOW <= value <= MAX_WINDOW:
                limit = value
                break
    for pattern in _REQUESTED_PATTERNS:
        match = pattern.search(message)
        if match:
            value = _to_int(match.group(1))
            if value and value >= MIN_WINDOW:
                requested = value
                break
    return limit, requested


# ── What is known about a model ─────────────────────────────────────────────

@dataclass
class _ModelFacts:
    limit: int | None = None
    learned_at: float = 0.0
    ratio: float = 1.0  # real tokens / estimated tokens
    ratio_floor: float = 0.0  # the ratio of a refused request; estimates never get bolder than that


_facts: dict[str, _ModelFacts] = {}
_loaded = False


def model_key(base_url: str | None, model: str) -> str:
    return f"{(base_url or '').strip().rstrip('/')}|{model}"


def _load_learned() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        stored = json.loads(config.get_all_cached().get(LEARNED_SETTING_KEY) or "{}")
        for key, item in stored.items():
            _facts.setdefault(key, _ModelFacts(limit=int(item["limit"]), learned_at=float(item["at"])))
    except (ValueError, KeyError, TypeError, AttributeError):
        logger.warning("Stored context window sizes are unreadable; they will be learned again")


async def _store_learned() -> None:
    from database import AsyncSessionLocal

    stored = {
        key: {"limit": facts.limit, "at": round(facts.learned_at)}
        for key, facts in _facts.items() if facts.limit
    }
    try:
        async with AsyncSessionLocal() as db:
            await config.set_setting(LEARNED_SETTING_KEY, json.dumps(stored), db)
    except Exception:
        logger.warning("Could not store the learned context window size", exc_info=True)


async def forget_learned_limits() -> None:
    """Called when the model settings change: the server may offer a different window now."""
    _load_learned()
    if any(facts.limit for facts in _facts.values()):
        _facts.clear()
        await _store_learned()


async def context_limit(base_url: str | None, model: str) -> int | None:
    """The window of a model in tokens, or None while it is unknown."""
    _load_learned()
    configured = None
    if model == await config.get_setting("llm_model", ""):
        configured = _to_int(await config.get_setting("llm_context_window", "") or "")
        if configured is not None and not MIN_WINDOW <= configured <= MAX_WINDOW:
            configured = None
    facts = _facts.get(model_key(base_url, model))
    learned = None
    if facts and facts.limit and time.time() - facts.learned_at < LEARNED_TTL_SECONDS:
        learned = facts.limit
    if configured and learned:
        return min(configured, learned)
    return configured or learned


async def learn_limit(base_url: str | None, model: str, limit: int) -> None:
    _load_learned()
    facts = _facts.setdefault(model_key(base_url, model), _ModelFacts())
    facts.limit = limit
    facts.learned_at = time.time()
    logger.info("Context window of %s: %d tokens", model, limit)
    await _store_learned()


def token_ratio(base_url: str | None, model: str) -> float:
    facts = _facts.get(model_key(base_url, model))
    return facts.ratio if facts else 1.0


def observe_usage(
    base_url: str | None, model: str, estimated: int, actual: int | None, *, refused: bool = False
) -> None:
    """Correct future estimates with the prompt size the server counted."""
    if not actual or estimated < 200 or actual < 200:
        return
    facts = _facts.setdefault(model_key(base_url, model), _ModelFacts())
    measured = min(3.0, max(0.4, actual / estimated))
    if refused:
        facts.ratio_floor = max(facts.ratio_floor, measured)
    # Rise at once (too low an estimate costs a refused request), fall slowly.
    eased = measured if measured > facts.ratio else facts.ratio * 0.7 + measured * 0.3
    facts.ratio = max(eased, facts.ratio_floor)


# ── Fitting a request ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class RequestBudget:
    history: int | None  # estimated tokens available for the history; None: no known limit
    max_output: int


def plan_budget(limit: int | None, fixed: int, max_output: int, ratio: float = 1.0) -> RequestBudget:
    """Split a window between the answer and the request."""
    if not limit:
        return RequestBudget(history=None, max_output=max_output)
    output = min(max_output, max(512, limit // 4))
    available = (limit - output) * SAFETY_MARGIN / max(ratio, 0.1)
    return RequestBudget(history=max(0, int(available) - fixed), max_output=output)


def clip_text(text: str, max_chars: int) -> str:
    """The beginning of a text (search results are ordered best first), cut at a line or word."""
    if len(text) <= max_chars:
        return text
    keep = max(0, max_chars - len(SHORTENED_NOTE))
    window = text[:keep]
    cut = max(window.rfind("\n"), window.rfind(" "))
    if cut > keep * 0.7:
        window = window[:cut]
    return window.rstrip() + SHORTENED_NOTE


def _with_text(message: Message, text: str) -> Message:
    return message.model_copy(update={"content": [TextPart(text=text)]})


def _is_turn_start(message: Message) -> bool:
    return message.role == "user" and not message.extract_text().startswith(SYSTEM_NOTICE_PREFIX)


@dataclass
class _Request:
    messages: list[Message]
    tokens: list[int] = field(init=False)

    def __post_init__(self) -> None:
        self.tokens = [message_tokens(message) for message in self.messages]

    @property
    def total(self) -> int:
        return sum(self.tokens)

    def replace(self, index: int, message: Message) -> None:
        self.messages[index] = message
        self.tokens[index] = message_tokens(message)

    def drop(self, start: int, end: int) -> None:
        del self.messages[start:end]
        del self.tokens[start:end]

    def current_turn(self) -> int:
        """Index of the user message that started the turn being answered."""
        for index in range(len(self.messages) - 1, -1, -1):
            if _is_turn_start(self.messages[index]):
                return index
        return 0


def fit_history(history: Sequence[Message], budget: int | None) -> list[Message]:
    """A copy of the history that fits the budget as far as possible; the input is not changed.

    The question being answered is never shortened, so the result can still be too large
    when the question alone does not fit.
    """
    request = _Request(list(history))
    if budget is None or request.total <= budget:
        return request.messages

    # 1. Earlier turns: the model's reasoning, then the text of tool results. The answers
    #    already contain what was taken from them.
    for index in range(request.current_turn()):
        message = request.messages[index]
        if message.role == "assistant" and any(isinstance(part, ThinkPart) for part in message.content):
            visible = [part for part in message.content if not isinstance(part, ThinkPart)]
            request.replace(index, message.model_copy(update={"content": visible}))
    for index in range(request.current_turn()):
        if request.total <= budget:
            return request.messages
        message = request.messages[index]
        if message.role == "tool":
            text = message.extract_text()
            if len(text) > OLD_TOOL_RESULT_CHARS:
                request.replace(index, _with_text(message, clip_text(text, OLD_TOOL_RESULT_CHARS)))

    # 2. The oldest whole turns. The summary of a condensed chat (two messages) stays.
    has_summary = bool(
        request.messages and request.messages[0].extract_text().startswith(SUMMARY_PREFIX)
    )
    first = 2 if has_summary else 0
    while request.total > budget:
        current = request.current_turn()
        if current <= first:
            break
        end = next(
            (i for i in range(first + 1, current + 1) if _is_turn_start(request.messages[i])),
            current,
        )
        request.drop(first, end)
    if request.total <= budget:
        return request.messages

    # 3. Tool results of the current turn: every result is cut to the same length, so short
    #    ones stay whole and the longest lose their least relevant end.
    start = request.current_turn()
    results = [
        (index, request.messages[index], request.messages[index].extract_text())
        for index in range(start, len(request.messages))
        if request.messages[index].role == "tool"
    ]
    if results:
        rest = request.total - sum(request.tokens[index] for index, _, _ in results)
        low, high = MIN_TOOL_RESULT_CHARS, max(len(text) for _, _, text in results)
        while high - low > 100:
            middle = (low + high) // 2
            size = sum(4 + estimate_tokens(clip_text(text, middle)) for _, _, text in results)
            if rest + size <= budget:
                low = middle
            else:
                high = middle
        for index, message, text in results:
            if len(text) > low:
                request.replace(index, _with_text(message, clip_text(text, low)))
    if request.total <= budget or not has_summary:
        return request.messages

    # 4. Last resort: the summary of the condensed chat.
    summary = request.messages[0].extract_text()
    spare = budget - (request.total - request.tokens[0])
    if spare > 200:
        request.replace(0, _with_text(request.messages[0], clip_text(summary, spare * 2)))
    else:
        request.drop(0, 2)
    return request.messages
