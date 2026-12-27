"""One model call that recovers from the failures an app user should not have to handle.

`resilient_step` wraps `kosong.step`:

* the request is fitted to the model's context window before it is sent, and when the
  server still refuses it as too long, the limit in its answer is learned and the request
  is shortened and sent again;
* an empty answer is asked for once more;
* a busy server (HTTP 429, or a dropped connection for background work) is asked again
  after a short wait.

Nothing is retried once text has reached the caller: the reader would see it twice.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Sequence

import kosong
from kosong.chat_provider import ChatProvider, ChatProviderError, StreamedMessagePart
from kosong.message import Message
from kosong.tooling import ToolResult, Toolset
from services import context_window as window
from utils.errors import error_kind

logger = logging.getLogger("service.resilient_step")

MAX_CONTEXT_RETRIES = 4
MAX_EMPTY_RETRIES = 1
# Waits before asking a busy server again. A person is waiting for the first list.
INTERACTIVE_WAITS = (2.0, 5.0)
BACKGROUND_WAITS = (5.0, 15.0, 30.0)

_OUTPUT_LIMIT = re.compile(
    r"max(?:_completion|_output)?_?tokens.{0,80}?(?:\[\s*1\s*,\s*(\d+)\s*\]|(?:at most|less than or equal to|<=|maximum(?: value)? (?:is|of))\s*(\d+))",
    re.IGNORECASE | re.DOTALL,
)


def _refused_output_limit(message: str) -> int | None:
    """The largest answer a model may write, when the server refused the requested size."""
    match = _OUTPUT_LIMIT.search(message)
    if not match:
        return None
    value = int(match.group(1) or match.group(2))
    return value if value >= 256 else None


async def resilient_step(
    *,
    chat_provider: ChatProvider,
    base_url: str | None,
    model: str,
    system_prompt: str,
    toolset: Toolset,
    history: Sequence[Message],
    max_output: int,
    interactive: bool = False,
    on_message_part: Callable | None = None,
    on_tool_result: Callable[[ToolResult], None] | None = None,
) -> "kosong.StepResult":
    fixed = window.fixed_tokens(system_prompt, toolset.tools)
    waits = list(INTERACTIVE_WAITS if interactive else BACKGROUND_WAITS)
    retryable = {"rate_limit"} if interactive else {"rate_limit", "connect", "provider"}
    context_retries = empty_retries = 0
    # Tightened when the server refuses a request without saying what its limit is.
    guessed_limit: int | None = None
    streamed = False

    async def forward(part: StreamedMessagePart) -> None:
        nonlocal streamed
        streamed = True
        if on_message_part:
            await on_message_part(part)

    while True:
        limit = guessed_limit or await window.context_limit(base_url, model)
        budget = window.plan_budget(limit, fixed, max_output, window.token_ratio(base_url, model))
        messages = window.fit_history(history, budget.history)
        estimated = fixed + sum(window.message_tokens(message) for message in messages)
        if len(messages) != len(history) or any(a is not b for a, b in zip(messages, history)):
            logger.info(
                "Request shortened for the context window: %d -> %d messages, about %d tokens, window %s",
                len(history), len(messages), estimated, limit,
            )
        try:
            result = await kosong.step(
                chat_provider=chat_provider.with_generation_kwargs(max_tokens=budget.max_output),
                system_prompt=system_prompt,
                toolset=toolset,
                history=messages,
                on_message_part=forward,
                on_tool_result=on_tool_result,
            )
        except ChatProviderError as exc:
            if streamed:
                raise
            kind = error_kind(exc)
            text = str(exc)

            output_limit = _refused_output_limit(text) if kind in ("bad_request", "context") else None
            if output_limit and output_limit < budget.max_output:
                logger.info("The model writes at most %d tokens; asking again with that limit", output_limit)
                max_output = output_limit
                continue

            if kind == "context" and context_retries < MAX_CONTEXT_RETRIES:
                context_retries += 1
                stated, requested = window.parse_context_limit(text)
                if requested:
                    # The size the server counted for this very request.
                    window.observe_usage(base_url, model, estimated, requested, refused=True)
                known = await window.context_limit(base_url, model)
                if stated and (known is None or stated < known):
                    await window.learn_limit(base_url, model, stated)
                    guessed_limit = None
                else:
                    # Refused at the limit already known, or no number given: aim lower.
                    guessed_limit = int((limit or estimated + budget.max_output) * 0.75)
                    if guessed_limit < window.MIN_WINDOW:
                        raise
                logger.warning("The request did not fit the context window; shortening it (try %d)", context_retries)
                continue

            if kind == "empty" and empty_retries < MAX_EMPTY_RETRIES:
                empty_retries += 1
                logger.warning("The model returned nothing; asking once more")
                continue

            if kind in retryable and waits:
                delay = waits.pop(0)
                logger.warning("Model service unavailable (%s); trying again in %.0f s", kind, delay)
                await asyncio.sleep(delay)
                continue
            raise

        if result.usage:
            window.observe_usage(base_url, model, estimated, result.usage.input)
        return result
