import asyncio
import contextlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import AsyncGenerator, Optional

from fastapi import UploadFile, APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies.auth import get_current_user
from dependencies.database import get_db
from dependencies.permissions import require_session
from models.message import Message
from models.session import Session
from models.user import User
from schemas.chat import ChatRequest, EditMessageRequest
from utils.errors import public_error_message
from utils.i18n import msg as ui_msg

router = APIRouter(prefix="/chat", tags=["chat"])
logger = logging.getLogger("chat_routes")

# The browser treats a stream that is silent for much longer than this as broken.
HEARTBEAT_SECONDS = 10.0

# Strong references to saves that outlive their response.
_background_tasks: set = set()

_STOPPED_LABELS = {
    "Chinese": "已停止生成",
    "Turkish": "Oluşturma durduruldu",
    "English": "Generation stopped",
}


def _stop_label(output_language: Optional[str]) -> str:
    from services.summary_service import normalize_output_language

    return _STOPPED_LABELS.get(
        normalize_output_language(output_language), _STOPPED_LABELS["English"]
    )


# A citation marker that was cut off when the answer stopped ("... [citation_1").
_CUT_CITATION = re.compile(r"\[(?:c(?:i(?:t(?:a(?:t(?:i(?:o(?:n(?:_\w*)?)?)?)?)?)?)?)?)?$")


async def _save_turn(
    session_id: str,
    agent,
    *,
    started_at: datetime,
    general_chat: bool,
    closing_note: str | None = None,
    error: str | None = None,
) -> str | None:
    """Store what the agent produced for one question; returns the id of the last answer row.

    A stopped or failed answer is stored too, with the text, tool work and sources the
    reader already saw. It uses its own database session, because the request's session may
    be closing while a cancelled response is torn down.
    """
    from database import AsyncSessionLocal

    finished_at = datetime.now(timezone.utc)
    turn = list(agent.conversation_history)
    if closing_note is not None or error is not None:
        partial = _CUT_CITATION.sub("", agent.partial_answer).rstrip()
        turn.append({
            "role": "assistant",
            "content": "\n\n".join(text for text in (partial, closing_note) if text),
            "reasoning_content": agent.partial_reasoning or None,
            "error": error,
        })
    if not turn:
        return None

    last_answer: Message | None = None
    async with AsyncSessionLocal() as db:
        for item in turn:
            if item["role"] == "assistant":
                calls = item.get("tool_calls")
                last_answer = Message(
                    session_id=session_id,
                    role="assistant",
                    content=item.get("content") or "",
                    reasoning_content=item.get("reasoning_content"),
                    tool_calls=json.dumps(calls, ensure_ascii=False) if calls else None,
                    started_at=started_at,
                    finished_at=finished_at,
                    # Marks answers given without sources so the UI can label them later too.
                    agent_role="general" if general_chat else None,
                    _error=item.get("error"),
                )
                db.add(last_answer)
            elif item["role"] == "tool":
                citations = item.get("citations")
                db.add(Message(
                    session_id=session_id,
                    role="tool",
                    content=item.get("content") or "",
                    tool_calls=json.dumps(
                        {"tool_call_id": item.get("tool_call_id"), "name": item.get("name")},
                        ensure_ascii=False,
                    ),
                    citations=json.dumps(citations, ensure_ascii=False) if citations else None,
                ))
            # One row at a time: the default created_at values order the messages of a turn.
            await db.flush()

        live_session = await db.get(Session, session_id)
        if live_session is None:
            # The chat was deleted while the answer was written.
            await db.rollback()
            return None
        live_session.citation_counter = max(agent.session_citation_counter, live_session.citation_counter or 0)
        live_session.next_citation_display_num = max(
            agent.session_next_display_num, live_session.next_citation_display_num or 1
        )
        live_session.message_count = (live_session.message_count or 0) + len(turn) + 1
        live_session.updated_at = finished_at
        if agent.last_total_tokens is not None:
            live_session.last_total_tokens = agent.last_total_tokens
        await db.commit()
        return last_answer.id if last_answer else None


async def _save_stopped_turn(session_id: str, agent, **kwargs) -> None:
    try:
        await _save_turn(session_id, agent, **kwargs)
    except Exception:
        logger.exception("Failed to save a stopped answer")


def _keep(coroutine) -> asyncio.Task:
    """Start a task that finishes even when the response that started it is gone."""
    task = asyncio.create_task(coroutine)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


async def _with_heartbeat(events: AsyncGenerator[dict, None], interval: float) -> AsyncGenerator[Optional[dict], None]:
    """The events of a stream, and None after every `interval` seconds without one.

    Closing this generator closes the stream, which ends a model call that is still running.
    """
    waiting: Optional[asyncio.Future] = None
    try:
        while True:
            waiting = waiting or asyncio.ensure_future(anext(events))
            done, _ = await asyncio.wait({waiting}, timeout=interval)
            if not done:
                yield None
                continue
            finished, waiting = waiting, None
            try:
                event = finished.result()
            except StopAsyncIteration:
                return
            yield event
    finally:
        if waiting is not None:
            waiting.cancel()
            await asyncio.gather(waiting, return_exceptions=True)
        await events.aclose()


async def _agent_sse(
    session_id: str,
    project_id: str,
    user_id: str,
    user_message: str,
    user_msg_id: str,
    file_ids: list[str],
    enable_web_search: bool = False,
    workflow_redis=None,
    output_language: Optional[str] = None,
    general_chat: bool = False,
) -> AsyncGenerator[str, None]:
    from agent.chat_agent import ChatAgent

    agent = ChatAgent()
    started_at = datetime.now(timezone.utc)
    settled = False  # the answer is saved, or being saved, by the code below
    error: str | None = None

    try:
        # The browser needs the id right away: editing or repeating the question must also
        # work when the answer fails or is stopped.
        yield _sse({"type": "user_message", "user_message_id": user_msg_id})

        try:
            events = agent.ask_stream(
                question=user_message,
                session_id=session_id,
                project_id=project_id,
                user_id=user_id,
                file_ids=file_ids or None,
                enable_web_search=enable_web_search,
                workflow_redis=workflow_redis,
                output_language=output_language,
                general_chat=general_chat,
            )
            async with contextlib.aclosing(_with_heartbeat(events, HEARTBEAT_SECONDS)) as beating:
                async for event in beating:
                    if event is None:
                        # A comment line: the browser learns that the server is still working.
                        yield ": waiting\n\n"
                        continue
                    if event["type"] == "error":
                        error = event["message"]
                        break
                    # The model's own transcript stays on the server.
                    yield _sse({k: v for k, v in event.items() if k != "conversation_history"})
        except Exception as exc:
            logger.exception("ChatAgent stream error")
            error = public_error_message(exc)

        settled = True
        try:
            # Shielded: a reader who leaves at this moment must not lose the finished answer.
            answer_id = await asyncio.shield(_keep(_save_turn(
                session_id, agent, started_at=started_at, general_chat=general_chat, error=error
            )))
        except Exception:
            logger.exception("Failed to save the answer")
            answer_id = None

        if error is not None:
            shown = bool(agent.partial_answer.strip() or agent.conversation_history)
            yield _sse({"type": "error", "message": error, "has_partial": shown})
        if answer_id:
            yield _sse({
                "type": "message_ids",
                "user_message_id": user_msg_id,
                "assistant_message_id": answer_id,
            })
    finally:
        if not settled:
            # Stopped by the reader (the connection closed).
            _keep(_save_stopped_turn(
                session_id,
                agent,
                started_at=started_at,
                general_chat=general_chat,
                closing_note=f"_{_stop_label(output_language)}_",
            ))


@router.post("/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    session = await require_session(db, body.session_id, current_user)

    user_msg = Message(
        session_id=body.session_id,
        role="user",
        content=body.message,
        used_file_ids="[]" if body.general_chat else (json.dumps(body.file_ids) if body.file_ids else None),
    )
    db.add(user_msg)
    await db.commit()

    return StreamingResponse(
        _agent_sse(session.id, session.project_id, current_user.id, body.message, user_msg.id,
                   [] if body.general_chat else body.file_ids,
                   enable_web_search=body.enable_web_search,
                   workflow_redis=request.app.state.redis,
                   output_language=body.output_language,
                   general_chat=body.general_chat),
        media_type="text/event-stream",
        headers={
            "Cache-Control":     "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/{session_id}/messages/{message_id}/edit")
async def edit_message_and_regenerate(
    session_id: str,
    message_id: str,
    body: EditMessageRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    session = await require_session(db, session_id, current_user)

    original_msg = await db.get(Message, message_id)
    if not original_msg:
        raise HTTPException(status_code=404, detail=ui_msg("message_not_found"))
    if original_msg.session_id != session_id:
        raise HTTPException(status_code=400, detail=ui_msg("message_not_in_session"))
    if original_msg.role != "user":
        raise HTTPException(status_code=400, detail=ui_msg("only_user_messages_editable"))

    now = datetime.now(timezone.utc)

    await db.execute(
        update(Message)
        .where(Message.session_id == session_id)
        .where(Message.deleted_at.is_(None))
        .where(Message.created_at >= original_msg.created_at)
        .values(deleted_at=now)
    )
    await db.commit()
    logger.info(f"[edit_message] soft-deleted message_id={message_id} and the messages after it")

    new_user_msg = Message(
        session_id=session_id,
        role="user",
        content=body.content,
        used_file_ids="[]" if body.general_chat else (json.dumps(body.file_ids) if body.file_ids else None),
        parent_message_id=message_id,
    )
    db.add(new_user_msg)

    if session.compact_trigger_message_id == message_id:
        session.compact_trigger_message_id = new_user_msg.id
        logger.info(f"[edit_message] updated compact_trigger_message_id: {message_id} -> {new_user_msg.id}")

    await db.commit()

    return StreamingResponse(
        _agent_sse(
            session.id, session.project_id, current_user.id, body.content, new_user_msg.id,
            [] if body.general_chat else (body.file_ids or []),
            enable_web_search=body.enable_web_search,
            workflow_redis=request.app.state.redis,
            output_language=body.output_language,
            general_chat=body.general_chat,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control":     "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


DICTATION_MAX_BYTES = 25 * 1024 * 1024


@router.post("/transcribe")
async def transcribe_dictation(
    file: UploadFile,
    current_user: User = Depends(get_current_user),
) -> dict:
    """Speech to text for the chat box, with the speech-to-text service set in Settings."""
    import os
    import tempfile

    import config
    from services.funasr_client import FunASRClient

    enabled, base_url, model, api_key = await config.resolve_funasr_config()
    if not enabled:
        raise HTTPException(status_code=503, detail=ui_msg("asr_not_configured_dictation"))

    data = await file.read(DICTATION_MAX_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail=ui_msg("dictation_empty"))
    if len(data) > DICTATION_MAX_BYTES:
        raise HTTPException(status_code=413, detail=ui_msg("dictation_too_long"))

    suffix = os.path.splitext(file.filename or "")[1] or ".wav"
    fd, path = tempfile.mkstemp(prefix="dictation_", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        result = await FunASRClient(base_url=base_url, api_key=api_key, model=model).transcribe(path)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

    if not result.success:
        raise HTTPException(status_code=502, detail=result.error_message or ui_msg("asr_failed"))
    return {"text": (result.full_text or "").strip()}

