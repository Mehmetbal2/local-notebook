import asyncio
import json
import logging
from typing import AsyncGenerator

import config
from agent.citation_parser import CitationParser
from agent.prompts import CHAT_AGENT_SYSTEM_PROMPT, GENERAL_CHAT_SYSTEM_PROMPT
from agent.tool_display import get_tool_display_info
from agent.tools.query_knowledge_base import (
    CitationState,
    QueryKnowledgeBaseTool,
)
from agent.tools.read_segments import ReadSegmentsTool
from agent.tools.file_tools import ListFilesTool, GetFileMetaTool, AskImageTool
from agent.tools.feature_tools import CreateFeatureGenerationTool, GetFeatureGenerationTool
from agent.tools.workflow_tools import (
    CreateWorkflowGenerationTool,
    GetWorkflowGenerationTool,
)

from kosong.chat_provider import ChatProviderError, StreamedMessagePart
from kosong.message import Message, TextPart, ThinkPart, ToolCall
from kosong.tooling import ToolResult
from kosong.tooling.simple import SimpleToolset
from services import context_window
from services.llm_provider import create_llm_chat_provider
from services.resilient_step import resilient_step
from services.usage_service import record_model_usage
from utils.errors import error_kind, public_error_message
from utils.i18n import msg as ui_msg

logger = logging.getLogger("chat_agent")

MAX_ITERATIONS = 20
MAX_OUTPUT_TOKENS = 8192
COMPACT_TOKEN_THRESHOLD = 90_000
# Below this window size the chat is condensed by what it would actually send (see _should_compact).
COMPACT_LARGE_WINDOW = 130_000
COMPACT_OUTPUT_TOKENS = 3000
COMPACT_MIN_STEPS = 10
COMPACT_MIN_ROUNDS = 3


class ChatAgent:

    def __init__(self):
        self.system_prompt = CHAT_AGENT_SYSTEM_PROMPT

        self._citation_state = CitationState()
        self._next_display_num = 1

        # What this turn produced so far. The route saves it when the answer is stopped or
        # fails, so the text, sources and tool work the reader already saw are kept.
        self.conversation_history: list[dict] = []
        self.partial_answer = ""
        self.partial_reasoning = ""
        self.last_total_tokens: int | None = None
        # id(message object) -> database id, to place the boundary of a condensed chat.
        self._message_db_ids: dict[int, str] = {}
        self._loaded_messages: list[Message] = []

    @property
    def session_citation_counter(self) -> int:
        return self._citation_state.citation_counter

    @property
    def session_next_display_num(self) -> int:
        return self._next_display_num

    async def ask_stream(
        self,
        question: str,
        session_id: str,
        project_id: str,
        user_id: str,
        file_ids: list[str] | None = None,
        enable_web_search: bool = False,
        workflow_redis=None,
        output_language: str | None = None,
        general_chat: bool = False,
    ) -> AsyncGenerator[dict, None]:
        api_key, base_url, model, api_format = await config.resolve_llm_provider_config()

        if not api_key:
            yield {"type": "error", "message": ui_msg("chat_llm_key_missing")}
            return
        if not model:
            yield {"type": "error", "message": ui_msg("chat_llm_model_missing")}
            return

        chat_provider = create_llm_chat_provider(
            model=model,
            api_key=api_key,
            base_url=base_url,
            api_format=api_format,
            max_tokens=MAX_OUTPUT_TOKENS,
        )

        self._citation_state.project_id = project_id
        self._citation_state.file_ids = file_ids

        kb_tool = QueryKnowledgeBaseTool(citation_state=self._citation_state)
        read_tool = ReadSegmentsTool(citation_state=self._citation_state)
        list_files_tool = ListFilesTool(citation_state=self._citation_state)
        file_meta_tool = GetFileMetaTool(citation_state=self._citation_state)
        ask_image_tool = AskImageTool(citation_state=self._citation_state)
        create_workflow_tool = CreateWorkflowGenerationTool(
            citation_state=self._citation_state,
            redis=workflow_redis,
            output_language=output_language,
        )
        create_feature_tool = CreateFeatureGenerationTool(
            citation_state=self._citation_state,
            redis=workflow_redis,
            output_language=output_language,
        )
        get_workflow_tool = GetWorkflowGenerationTool(
            citation_state=self._citation_state,
        )
        get_feature_tool = GetFeatureGenerationTool(
            citation_state=self._citation_state,
        )
        tools = [
            kb_tool,
            read_tool,
            list_files_tool,
            file_meta_tool,
            ask_image_tool,
            create_feature_tool,
            get_feature_tool,
            create_workflow_tool,
            get_workflow_tool,
        ]
        system_prompt = self.system_prompt
        if general_chat:
            # No sources selected: no source tools and no tool launches, only (optional) web search.
            tools = []
            system_prompt = GENERAL_CHAT_SYSTEM_PROMPT

        if enable_web_search:
            from agent.tools.web_search import WebSearchTool
            web_search_tool = await WebSearchTool.create(self._citation_state)
            tools.append(web_search_tool)
            logger.info(f"web search tool added (searxng={web_search_tool.base_url})")

        toolset = SimpleToolset(tools)

        history = await self._load_history(session_id)

        fixed_size = context_window.fixed_tokens(system_prompt, tools)
        boundary = self._find_compact_boundary(history)
        if boundary and await self._should_compact(
            session_id, history, boundary, question, base_url, model, fixed_size
        ):
            yield {"type": "compacting"}
            try:
                await self._execute_compact(
                    session_id=session_id,
                    history=history,
                    boundary_idx=boundary,
                    chat_provider=chat_provider,
                    base_url=base_url,
                    user_id=user_id,
                    model=model,
                )
                self._citation_state = CitationState()
                self._citation_state.project_id = project_id
                self._citation_state.file_ids = file_ids
                for tool in tools:
                    tool.state = self._citation_state
                history = await self._load_history(session_id)
                yield {"type": "compact_done"}
            except Exception as e:
                logger.exception("[compact] failed, continuing with the full history")
                yield {"type": "compact_failed", "message": public_error_message(e)}

        # The route saves the question before the answer starts, so it is normally the last
        # message of the loaded history already.
        if not (history and history[-1].role == "user" and history[-1].extract_text() == question):
            history.append(Message(role="user", content=question))

        citation_parser = CitationParser(
            citation_map=self._citation_state.citations_map,
            start_display_num=self._next_display_num,
        )

        logger.info(
            f"[LLM] model={model} format={api_format} base_url={base_url} "
            f"tools={[t.name for t in toolset.tools]} messages_count={len(history)}"
        )

        yield {"type": "start"}

        conversation_history = self.conversation_history
        asked_for_text = False

        for iteration in range(MAX_ITERATIONS):
            is_final = iteration == MAX_ITERATIONS - 1

            if is_final:
                history.append(Message(
                    role="user",
                    content=(
                        f"{context_window.SYSTEM_NOTICE_PREFIX} The tool-call limit has been reached. "
                        "Answer immediately using the information already available, "
                        "and do not call any more tools."
                    ),
                ))

            part_queue: asyncio.Queue[StreamedMessagePart | None] = asyncio.Queue()

            async def on_message_part(part: StreamedMessagePart, queue=part_queue) -> None:
                queue.put_nowait(part)

            def on_tool_result(result: ToolResult) -> None:
                logger.info(f"[tool_result] {result}")

            step_task = asyncio.create_task(
                resilient_step(
                    chat_provider=chat_provider,
                    base_url=base_url,
                    model=model,
                    system_prompt=system_prompt,
                    toolset=toolset,
                    history=history,
                    max_output=MAX_OUTPUT_TOKENS,
                    interactive=True,
                    on_message_part=on_message_part,
                    on_tool_result=on_tool_result,
                )
            )
            # The parts are queued before the task finishes, so this marker comes last.
            step_task.add_done_callback(lambda _task, queue=part_queue: queue.put_nowait(None))

            self.partial_answer = ""
            self.partial_reasoning = ""

            try:
                while (part := await part_queue.get()) is not None:
                    if isinstance(part, TextPart):
                        self.partial_answer += part.text
                    elif isinstance(part, ThinkPart):
                        self.partial_reasoning += part.think
                    async for event in self._process_part(part, citation_parser):
                        yield event

                step_result = await step_task
            except ChatProviderError as e:
                logger.warning("ChatAgent provider error: %s", e)
                yield {"type": "error", "message": public_error_message(e)}
                return
            except Exception as e:
                logger.exception("ChatAgent error")
                yield {"type": "error", "message": public_error_message(e)}
                return
            finally:
                # The reader stopped the answer or left: end the model call too.
                if not step_task.done():
                    step_task.cancel()

            if step_result.usage:
                await record_model_usage(user_id=user_id, model=model, usage=step_result.usage)
                self.last_total_tokens = step_result.usage.total

            raw_content = self.partial_answer
            iteration_reasoning = self.partial_reasoning

            if step_result.tool_calls and not is_final:
                tools_display = []
                for tc in step_result.tool_calls:
                    arguments = {}
                    try:
                        parsed = json.loads(tc.function.arguments or "{}")
                        if isinstance(parsed, dict):
                            arguments = parsed
                    except json.JSONDecodeError:
                        pass
                    tools_display.append({
                        "name": tc.function.name,
                        "arguments": arguments,
                        **get_tool_display_info(tc.function.name),
                    })
                yield {"type": "tool_executing", "tools": tools_display}

                tool_results = await step_result.tool_results()

                history.append(step_result.message)

                tool_outputs: list[tuple[str, str, str]] = []
                generation_events: list[dict] = []
                for tc, tr in zip(step_result.tool_calls, tool_results):
                    output_str = self._tool_result_to_text(tr)
                    history.append(Message(
                        role="tool",
                        content=output_str,
                        tool_call_id=tc.id,
                    ))
                    tool_outputs.append((output_str, tc.id, tc.function.name))

                    extras = getattr(getattr(tr, "return_value", None), "extras", None) or {}
                    workflow_started = extras.get("workflow_started")
                    if isinstance(workflow_started, dict):
                        generation_events.append({
                            "type": "workflow_started",
                            **workflow_started,
                        })
                    feature_started = extras.get("feature_started")
                    if isinstance(feature_started, dict):
                        generation_events.append({
                            "type": "feature_started",
                            **feature_started,
                        })

                for event in citation_parser.flush():
                    yield event
                self._sync_display_nums(citation_parser)

                for event in generation_events:
                    yield event

                self.partial_answer = self.partial_reasoning = ""
                conversation_history.append({
                    "role": "assistant",
                    "content": raw_content,
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments or "{}",
                            },
                        }
                        for tc in step_result.tool_calls
                    ],
                    "reasoning_content": iteration_reasoning or None,
                })
                for output_str, tc_id, tc_name in tool_outputs:
                    conversation_history.append({
                        "role": "tool",
                        "content": output_str,
                        "tool_call_id": tc_id,
                        "name": tc_name,
                        "citations": dict(self._citation_state.citations_map),
                    })

                citation_parser = CitationParser(
                    citation_map=self._citation_state.citations_map,
                    start_display_num=self._next_display_num,
                )
                continue

            if not raw_content.strip() and not asked_for_text and not is_final:
                # Some reasoning models think and then stop without writing an answer.
                asked_for_text = True
                logger.warning("The model wrote no visible answer; asking for it once")
                history.append(Message(
                    role="user",
                    content=(
                        f"{context_window.SYSTEM_NOTICE_PREFIX} Your last reply contained no visible text. "
                        "Write the answer to the question now."
                    ),
                ))
                continue

            for event in citation_parser.flush():
                yield event
            self._sync_display_nums(citation_parser)

            if not raw_content.strip():
                yield {"type": "error", "message": ui_msg("chat_step_limit" if is_final else "err_empty")}
                return

            self.partial_answer = self.partial_reasoning = ""
            conversation_history.append({
                "role": "assistant",
                "content": raw_content,
                "reasoning_content": iteration_reasoning or None,
            })

            citation_summary = citation_parser.get_citation_summary()

            yield {
                "type": "citations",
                "citation_summary": citation_summary,
                "citation_counter": self.session_citation_counter,
                "next_citation_display_num": self.session_next_display_num,
                "conversation_history": conversation_history,
                "last_total_tokens": self.last_total_tokens,
            }
            yield {"type": "done"}
            return

        yield {"type": "error", "message": ui_msg("chat_step_limit")}

    async def _process_part(
        self,
        part: StreamedMessagePart,
        citation_parser: CitationParser,
    ) -> AsyncGenerator[dict, None]:
        from kosong.message import ToolCallPart

        if isinstance(part, TextPart):
            for event in citation_parser.feed(part.text):
                yield event
        elif isinstance(part, ThinkPart):
            for event in citation_parser.feed(part.think):
                if event["type"] == "text":
                    yield {"type": "reasoning", "content": event["content"]}
                elif event["type"] == "citation_ref":
                    yield {"type": "reasoning_citation_ref", **{k: v for k, v in event.items() if k != "type"}}
        elif isinstance(part, (ToolCall, ToolCallPart)):
            pass

    @staticmethod
    def _tool_result_to_text(result: ToolResult) -> str:
        return_value = getattr(result, "return_value", None)
        output = getattr(return_value, "output", None)

        if isinstance(output, str) and output:
            return output
        if isinstance(output, list):
            chunks = []
            for item in output:
                text = getattr(item, "text", None)
                if isinstance(text, str):
                    chunks.append(text)
                else:
                    chunks.append(str(item))
            return "".join(chunks)
        if output is not None and not isinstance(output, str):
            return str(output)

        message = getattr(return_value, "message", None)
        if isinstance(message, str) and message:
            return message
        return str(result)

    def _advance_citation_numbering(self, citations: dict) -> None:
        """Keep new citation keys and display numbers past every one already used in this session.

        Sessions saved before the counters were persisted have counter 0 although their
        history already uses citation_0..N; reusing those keys would point old answers at
        new passages.
        """
        from services.citation_history import max_citation_index

        highest_key = max_citation_index(citations.keys())
        if highest_key + 1 > self._citation_state.citation_counter:
            self._citation_state.citation_counter = highest_key + 1
        highest_display = max(
            (meta.get("display_num") for meta in citations.values()
             if isinstance(meta, dict) and isinstance(meta.get("display_num"), int)),
            default=0,
        )
        if highest_display + 1 > self._next_display_num:
            self._next_display_num = highest_display + 1

    async def _load_history(self, session_id: str) -> list[Message]:
        from database import AsyncSessionLocal
        from models.message import Message as DBMessage
        from models.session import Session as DBSession
        from sqlalchemy import select

        messages: list[Message] = []
        self._message_db_ids = {}
        async with AsyncSessionLocal() as db:
            session_obj = await db.get(DBSession, session_id)
            if session_obj:
                self._citation_state.citation_counter = session_obj.citation_counter or 0
                self._next_display_num = session_obj.next_citation_display_num or 1

            query = (
                select(DBMessage)
                .where(DBMessage.session_id == session_id)
                .where(DBMessage.deleted_at.is_(None))
                .order_by(DBMessage.created_at.asc())
            )

            # A condensed chat: the summary replaces the messages up to the boundary. Without
            # the boundary message the summary's place is unknown, so all messages are used.
            boundary_msg = None
            if session_obj and session_obj.compact_summary and session_obj.compact_message_id:
                boundary_msg = await db.get(DBMessage, session_obj.compact_message_id)
            has_compact = boundary_msg is not None

            if has_compact:
                query = query.where(DBMessage.created_at > boundary_msg.created_at)
                if session_obj.compact_citations_json:
                    try:
                        snapshot = json.loads(session_obj.compact_citations_json)
                        if isinstance(snapshot, dict):
                            self._citation_state.citations_map.update(snapshot)
                            self._advance_citation_numbering(snapshot)
                    except json.JSONDecodeError:
                        logger.warning("[load_history] could not parse compact_citations_json")

                messages.append(Message(
                    role="user",
                    content=f"{context_window.SUMMARY_PREFIX}\n{session_obj.compact_summary}",
                ))
                messages.append(Message(
                    role="assistant",
                    content="Understood. I have the prior conversation context. Please continue.",
                ))

            result = await db.execute(query)
            db_rows = list(result.scalars().all())

            for msg in db_rows:
                content = msg.content or ""
                role = msg.role

                if msg._error:
                    content = f"{content}\n[This answer was interrupted by an error.]".strip()

                if role == "tool":
                    if msg.citations:
                        try:
                            citations_data = json.loads(msg.citations)
                            if isinstance(citations_data, dict):
                                self._citation_state.citations_map.update(citations_data)
                                self._advance_citation_numbering(citations_data)
                        except json.JSONDecodeError:
                            pass

                    tool_call_id = None
                    if msg.tool_calls:
                        try:
                            tc_data = json.loads(msg.tool_calls)
                            if isinstance(tc_data, dict):
                                tool_call_id = tc_data.get("tool_call_id")
                        except json.JSONDecodeError:
                            pass

                    messages.append(Message(
                        role="tool",
                        content=content,
                        tool_call_id=tool_call_id,
                    ))

                elif role == "assistant":
                    tool_calls_list = None
                    if msg.tool_calls:
                        try:
                            tc_data = json.loads(msg.tool_calls)
                            if isinstance(tc_data, list):
                                tool_calls_list = [
                                    ToolCall(
                                        id=tc.get("id", f"call_{i}"),
                                        function=ToolCall.FunctionBody(
                                            name=tc.get("function", {}).get("name", ""),
                                            arguments=tc.get("function", {}).get("arguments", "{}"),
                                        ),
                                    )
                                    for i, tc in enumerate(tc_data)
                                ]
                        except json.JSONDecodeError:
                            pass

                    msg_content: list = []
                    if msg.reasoning_content:
                        msg_content.append(ThinkPart(think=msg.reasoning_content))
                    if content:
                        msg_content.append(TextPart(text=content))

                    kwargs: dict = {"role": "assistant", "content": msg_content}
                    if tool_calls_list:
                        kwargs["tool_calls"] = tool_calls_list
                    messages.append(Message(**kwargs))

                else:
                    messages.append(Message(role=role, content=content))

                self._message_db_ids[id(messages[-1])] = msg.id

        # Keeps the loaded objects alive, so their id() cannot be reused by a later message.
        self._loaded_messages = messages
        messages = self._sanitize_tool_history(messages)

        for cid, meta in self._citation_state.citations_map.items():
            ctype = meta.get("type", "segment")
            if ctype == "segment" and meta.get("segment_id"):
                self._citation_state.segment_to_citation[meta["segment_id"]] = cid
            elif ctype == "image" and meta.get("image_id"):
                self._citation_state.image_to_citation[meta["image_id"]] = cid

        logger.info(
            f"[load_history] session={session_id} messages={len(messages)} "
            f"citations={len(self._citation_state.citations_map)} "
            f"citation_counter={self._citation_state.citation_counter} "
            f"next_display_num={self._next_display_num} "
            f"compact={'yes' if has_compact else 'no'}"
        )
        return messages

    @staticmethod
    def _message_has_text(message: Message) -> bool:
        return any(
            isinstance(part, TextPart) and bool(part.text.strip())
            for part in message.content
        )

    @staticmethod
    def _message_without_tool_calls(message: Message) -> Message | None:
        if not ChatAgent._message_has_text(message):
            return None
        return Message(role=message.role, content=message.content)

    @staticmethod
    def _sanitize_tool_history(messages: list[Message]) -> list[Message]:
        sanitized: list[Message] = []
        i = 0

        while i < len(messages):
            message = messages[i]
            role = message.role if isinstance(message.role, str) else str(message.role)

            if role == "tool":
                logger.warning("[load_history] dropping orphan tool result from model history")
                i += 1
                continue

            if role != "assistant" or not message.tool_calls:
                sanitized.append(message)
                i += 1
                continue

            required_ids = [tc.id for tc in message.tool_calls]
            required_set = set(required_ids)
            tool_messages: list[Message] = []
            seen_ids: set[str] = set()
            j = i + 1

            while j < len(messages):
                next_message = messages[j]
                next_role = (
                    next_message.role
                    if isinstance(next_message.role, str)
                    else str(next_message.role)
                )
                if next_role != "tool":
                    break

                if next_message.tool_call_id in required_set:
                    tool_messages.append(next_message)
                    seen_ids.add(next_message.tool_call_id)
                else:
                    logger.warning(
                        "[load_history] dropping unmatched tool result "
                        f"id={next_message.tool_call_id}"
                    )
                j += 1

            if required_set.issubset(seen_ids):
                sanitized.append(message)
                by_id = {tool_message.tool_call_id: tool_message for tool_message in tool_messages}
                for tool_call_id in required_ids:
                    tool_message = by_id.get(tool_call_id)
                    if tool_message:
                        sanitized.append(tool_message)
            else:
                missing = sorted(required_set - seen_ids)
                logger.warning(
                    "[load_history] dropping incomplete assistant tool call block "
                    f"missing_results={missing}"
                )
                fallback = ChatAgent._message_without_tool_calls(message)
                if fallback:
                    sanitized.append(fallback)

            i = j

        return sanitized

    def _sync_display_nums(self, parser: CitationParser):
        for citation_id, display_num in parser.id_to_display.items():
            if citation_id in self._citation_state.citations_map:
                entry = self._citation_state.citations_map[citation_id]
                if entry.get("display_num") is None:
                    entry["display_num"] = display_num
        self._next_display_num = parser.display_num

    async def _should_compact(
        self,
        session_id: str,
        history: list[Message],
        boundary_idx: int,
        new_question: str,
        base_url: str | None,
        model: str,
        fixed_size: int,
    ) -> bool:
        """Whether the chat has grown enough to be worth condensing before this answer."""
        limit = await context_window.context_limit(base_url, model)
        if limit and limit < COMPACT_LARGE_WINDOW:
            # A small window: tool results of earlier turns are shortened on every request
            # anyway (context_window.fit_history), so only the rest of the chat counts.
            # Condense once it fills more than half of the room for the history.
            ratio = context_window.token_ratio(base_url, model)
            room = context_window.plan_budget(limit, fixed_size, MAX_OUTPUT_TOKENS, ratio).history or 0
            sizes = [
                min(context_window.message_tokens(message), context_window.OLD_TOOL_RESULT_CHARS // 2)
                if message.role == "tool"
                else context_window.estimate_tokens(message.extract_text())
                for message in history
            ]
            size = sum(sizes)
            condensed_before = history[0].extract_text().startswith(context_window.SUMMARY_PREFIX)
            if sum(sizes[2 if condensed_before else 0:boundary_idx]) < max(room // 4, 800):
                return False  # Little to gain; otherwise a very small window condenses every turn.
            threshold = room // 2
        else:
            from database import AsyncSessionLocal
            from models.session import Session as DBSession

            async with AsyncSessionLocal() as db:
                session_obj = await db.get(DBSession, session_id)
                if not session_obj or session_obj.last_total_tokens is None:
                    return False
                size = session_obj.last_total_tokens + context_window.estimate_tokens(new_question)
            threshold = COMPACT_TOKEN_THRESHOLD
        if size > threshold:
            logger.info(f"[compact] triggered: about {size} tokens > {threshold} (window {limit})")
            return True
        return False

    async def _execute_compact(
        self,
        session_id: str,
        history: list[Message],
        boundary_idx: int,
        chat_provider,
        base_url: str | None,
        user_id: str,
        model: str,
    ) -> None:
        from database import AsyncSessionLocal
        from models.message import Message as DBMessage
        from models.session import Session as DBSession
        from sqlalchemy import select

        messages_to_compact = history[:boundary_idx]
        logger.info(
            f"[compact] compacting {len(messages_to_compact)} messages, "
            f"keeping {len(history) - boundary_idx}"
        )
        # Everything before the first kept message is replaced by the summary. The id is used,
        # not a count: rows that were dropped while loading would shift a count.
        first_kept_id = next(
            (self._message_db_ids[id(m)] for m in history[boundary_idx:] if id(m) in self._message_db_ids),
            None,
        )
        if first_kept_id is None:
            raise ValueError("no saved message after the compact boundary")

        compact_system_prompt = (
            "You are the conversation compaction module for a document Q&A system. "
            "Your task is to compress a long conversation history into a structured "
            "summary so the system can continue answering future user questions "
            "without losing key context.\n\n"
            "You are not a participant in the conversation. Summarize objectively, "
            "concisely, and in the third person."
        )

        compact_instructions = (
            "Compress the conversation history below into a structured summary within "
            "1000 words.\n\n"
            "## Output Requirements\n"
            "1. **Completed tasks and key findings**: summarize the user's questions "
            "and the assistant's core answers. If answers cited document content, "
            "preserve the exact `[citation_X]` markers without changing their format.\n"
            "2. **Ongoing tasks**: note questions the user has not yet received a "
            "complete answer to.\n"
            "3. **User preferences and key context**: record points the user emphasized, "
            "relevant file names, topics, and constraints.\n\n"
            "## Notes\n"
            "- Keep only information that is useful for later turns; omit pleasantries, "
            "repetition, and corrected mistakes.\n"
            "- Do not invent citation markers. Preserve only markers that actually "
            "appear in the conversation.\n"
            "- Write the summary in English to avoid biasing future assistant replies "
            "toward any user-facing language. Future replies must still follow the "
            "latest user's language.\n\n"
            "## Conversation History\n"
        )
        summary_result = None
        for attempt in range(2):
            limit = await context_window.context_limit(base_url, model)
            room = context_window.plan_budget(
                limit,
                context_window.estimate_tokens(compact_system_prompt + compact_instructions),
                COMPACT_OUTPUT_TOKENS,
                context_window.token_ratio(base_url, model),
            ).history
            try:
                summary_result = await resilient_step(
                    chat_provider=chat_provider,
                    base_url=base_url,
                    model=model,
                    system_prompt=compact_system_prompt,
                    toolset=SimpleToolset([]),
                    history=[Message(
                        role="user",
                        content=compact_instructions + self._format_messages_for_compact(messages_to_compact, room),
                    )],
                    max_output=COMPACT_OUTPUT_TOKENS,
                    interactive=True,
                )
                break
            except ChatProviderError as e:
                # The first refusal teaches the window size; the text is then cut to it.
                if attempt or error_kind(e) != "context":
                    raise
        await record_model_usage(
            user_id=user_id,
            model=model,
            usage=summary_result.usage,
        )
        summary_text = summary_result.message.extract_text()

        if not summary_text.strip():
            raise ValueError("LLM returned an empty summary")

        logger.info(f"[compact] summary generated, length={len(summary_text)}")

        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(DBMessage)
                .where(DBMessage.session_id == session_id)
                .where(DBMessage.deleted_at.is_(None))
                .order_by(DBMessage.created_at.asc())
            )
            db_ids = [message.id for message in result.scalars().all()]
            boundary_pos = db_ids.index(first_kept_id) - 1
            if boundary_pos < 0:
                raise ValueError("nothing to compact before the first kept message")
            boundary_message_id = db_ids[boundary_pos]

            session_obj = await db.get(DBSession, session_id)

            trigger_result = await db.execute(
                select(DBMessage)
                .where(DBMessage.session_id == session_id)
                .where(DBMessage.deleted_at.is_(None))
                .where(DBMessage.role == "user")
                .order_by(DBMessage.created_at.desc())
                .limit(1)
            )
            trigger_msg = trigger_result.scalar_one_or_none()

            session_obj.compact_summary = summary_text
            session_obj.compact_citations_json = json.dumps(
                self._citation_state.citations_map, ensure_ascii=False
            )
            session_obj.compact_message_id = boundary_message_id
            session_obj.compact_trigger_message_id = trigger_msg.id if trigger_msg else None
            await db.commit()

        logger.info(
            f"[compact] saved: boundary_msg={boundary_message_id}, "
            f"trigger_msg={trigger_msg.id if trigger_msg else None}"
        )

    @staticmethod
    def _find_compact_boundary(history: list[Message]) -> int:
        """Index of the first message to keep, or 0 when there is too little to condense."""
        total = len(history)
        if total < COMPACT_MIN_STEPS + 2:
            return 0

        round_count = 0
        round_boundary = total
        for i in range(total - 1, -1, -1):
            msg = history[i]
            role = msg.role if isinstance(msg.role, str) else str(msg.role)
            if role == "user":
                round_count += 1
                if round_count >= COMPACT_MIN_ROUNDS:
                    round_boundary = i
                    break

        step_boundary = max(0, total - COMPACT_MIN_STEPS)
        while step_boundary > 0:
            msg = history[step_boundary]
            role = msg.role if isinstance(msg.role, str) else str(msg.role)
            if role == "user":
                break
            step_boundary -= 1

        boundary = min(round_boundary, step_boundary)
        # Two messages are the summary of an earlier condensing.
        return boundary if boundary > 2 else 0

    @staticmethod
    def _format_messages_for_compact(messages: list[Message], max_tokens: int | None = None) -> str:
        """The messages as text, each one cut shorter as needed to stay within max_tokens."""
        text = ""
        for cap in (100_000, 4000, 2000, 1000, 500, 200):
            lines = []
            for message in messages:
                content = message.extract_text()
                limit = min(cap, 500) if message.role == "tool" else cap
                if len(content) > limit:
                    content = content[:limit] + "..."
                lines.append(f"[{message.role}]: {content}")
            text = "\n\n".join(lines)
            if max_tokens is None or context_window.estimate_tokens(text) <= max_tokens:
                break
        return text
