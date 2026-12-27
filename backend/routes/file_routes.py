import asyncio
import hashlib
import json
import logging
import os
import unicodedata
from pathlib import Path

import aiofiles
from fastapi import APIRouter, Body, Depends, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse as FastAPIFileResponse
from pydantic import BaseModel
from sqlalchemy import delete as sa_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from dependencies.auth import get_current_user, get_current_user_query_or_header
from dependencies.database import get_db
from dependencies.permissions import require_file, require_project
from models.file import File
from models.project import Project
from models.user import User
from paths import get_upload_dir, resolve_stored_path, safe_join, to_portable_path
from schemas.file import FileResponse
from utils.text_decoding import looks_like_binary
from utils.i18n import msg as ui_msg

logger = logging.getLogger(__name__)

UPLOAD_DIR = get_upload_dir()
UPLOAD_CHUNK_SIZE = 1024 * 1024
DOCUMENT_EXTENSIONS = {"pdf", "docx", "doc", "txt", "md", "markdown", "htm", "html", "epub"}
TEXT_EXTENSIONS = {"txt", "md", "markdown", "htm", "html"}
IMAGE_EXTENSIONS = {"jpg", "jpeg", "png"}
AUDIO_EXTENSIONS = {"wav", "mp3", "m4a"}
ALLOWED_EXTENSIONS = {
    *(f".{ext}" for ext in DOCUMENT_EXTENSIONS),
    *(f".{ext}" for ext in IMAGE_EXTENSIONS),
    *(f".{ext}" for ext in AUDIO_EXTENSIONS),
}

router = APIRouter(prefix="/projects/{project_id}/files", tags=["files"])


def _file_type(filename: str) -> str:
    ext = Path(filename).suffix.lower().lstrip(".")
    aliases = {"htm": "html", "markdown": "md"}
    ext = aliases.get(ext, ext)
    if ext in DOCUMENT_EXTENSIONS | IMAGE_EXTENSIONS | AUDIO_EXTENSIONS:
        return ext
    return "unknown"


def _format_audio_time_range(start_ms: int, end_ms: int) -> str:
    return f"{_format_audio_time(start_ms)}-{_format_audio_time(end_ms)}"


def _format_audio_time(ms: int) -> str:
    total_seconds = max(0, int(ms or 0) // 1000)
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    if hours:
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def _int_or_none(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _get_pdf_page_count_sync(file_path: str) -> int:
    """Page count read in the memory- and time-limited child process (0 on failure)."""
    from workers.parsers.pdf_limits import isolated_page_count

    return isolated_page_count(file_path)


async def _get_file_or_404(
    db: AsyncSession,
    file_id: str,
    current_user: User,
    project_id: str | None = None,
) -> File:
    return await require_file(db, file_id, current_user, project_id)


def _resolve_db_file_path(db_file: File) -> Path:
    return Path(
        resolve_stored_path(
            db_file.file_path,
            project_id=db_file.project_id,
            file_name=db_file.file_name,
        )
    )


def _request_output_language() -> str:
    """Model output language matching the interface language of the current request."""
    from utils.i18n import current_language

    return {"tr": "Turkish", "zh": "Chinese"}.get(current_language(), "English")


ACTIVE_FILE_STATUSES = {"pending", "processing"}
STOPPABLE_TO_RETRY_STATUSES = {"cancelled", "failed", "ready"}
MAX_BATCH_FILES = 200


def _local_queue(request: Request | None):
    from services.local_queue import LocalTaskQueue

    queue = getattr(request.app.state, "redis", None) if request is not None else None
    return queue if isinstance(queue, LocalTaskQueue) else None


async def _stop_file_processing(request: Request | None, db: AsyncSession, db_file: File, wait: bool = False) -> bool:
    """Stop a pending or running parse. Returns True when there was something to stop.

    The file is marked 'cancelled' right away; the parse task notices it (or is cancelled
    directly when it runs in the embedded queue), removes what it already stored and exits.
    """
    if db_file.status not in ACTIVE_FILE_STATUSES:
        return False
    db_file.status = "cancelled"
    db_file.error_message = None
    db_file.processing_message = None
    await db.commit()

    queue = _local_queue(request)
    if queue is not None and db_file.job_id:
        if queue.cancel_job(db_file.job_id) and wait:
            await queue.wait_job(db_file.job_id, timeout=8.0)
    return True


async def _delete_file(db: AsyncSession, db_file: File, request: Request | None = None) -> None:
    from models.segment import Segment
    from models.block import Block
    from models.image import Image
    from models.project import Project

    project_id = db_file.project_id
    # Files processed before the language was stored have none; fall back to the UI
    # language so the rebuilt overview is not silently written in English.
    output_language = db_file.output_language or _request_output_language()

    # A running parse would keep writing blocks and vectors for a file that no longer exists.
    await _stop_file_processing(request, db, db_file, wait=True)

    try:
        _resolve_db_file_path(db_file).unlink(missing_ok=True)
    except Exception:
        pass

    try:
        from services.vector_service import delete_by_file
        await asyncio.wait_for(
            asyncio.to_thread(delete_by_file, db_file.project_id, db_file.id),
            timeout=5.0,
        )
    except Exception:
        pass

    await db.execute(sa_delete(Segment).where(Segment.file_id == db_file.id))
    await db.execute(sa_delete(Block).where(Block.file_id == db_file.id))
    await db.execute(sa_delete(Image).where(Image.file_id == db_file.id))
    await db.delete(db_file)
    from services import keyword_search
    from services.project_search import forget_file

    file_id = db_file.id
    forget_file(file_id)
    # A project overview that mentioned this file is now wrong; clear it rather than
    # leaving a stale description ("one PDF" for a project with zero files).
    project = await db.get(Project, project_id)
    summary_cleared = bool(project is not None and (project.summary or "").strip())
    if summary_cleared:
        project.summary = None
    await db.commit()
    try:
        await asyncio.to_thread(keyword_search.forget_files, [file_id])
    except Exception:
        logger.warning("Could not remove %s from the keyword index", file_id, exc_info=True)

    # Rebuild the overview from the remaining sources in the background: the user should
    # not wait for an LLM call while deleting a file.
    from sqlalchemy import func

    remaining_ready = await db.scalar(
        select(func.count())
        .select_from(File)
        .where(File.project_id == project_id, File.status == "ready")
    )
    app_state = getattr(getattr(request, "app", None), "state", None)
    queue = getattr(app_state, "redis", None) if app_state is not None else None
    if queue is not None and remaining_ready and summary_cleared:
        try:
            await queue.enqueue_job(
                "refresh_project_summary_task", project_id, output_language
            )
        except Exception as exc:
            logger.warning(f"Could not enqueue project summary refresh for {project_id}: {exc}")


@router.get("", response_model=list[FileResponse])
async def list_files(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[FileResponse]:
    await require_project(db, project_id, current_user)
    result = await db.execute(
        select(File)
        .where(File.project_id == project_id)
        .order_by(File.created_at.desc())
    )
    return result.scalars().all()


def _reserve_upload_path(project_dir: Path, file_name: str) -> Path:
    """Create an empty, not yet used file for an upload and return its path.

    A second upload with the same name gets "name (2).ext" on disk: writing to
    the existing path replaced the first source's file while both records
    stayed, so its citations pointed at other content and deleting either
    record removed the shared file. The file is created exclusively, so two
    uploads at the same moment cannot pick the same path either. The record
    keeps the name the user gave.
    """
    stem, suffix = Path(file_name).stem, Path(file_name).suffix
    for attempt in range(1, 1000):
        candidate = safe_join(project_dir, file_name if attempt == 1 else f"{stem} ({attempt}){suffix}")
        try:
            os.close(os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            return candidate
        except FileExistsError:
            continue
    raise ValueError("no free file name")


def _file_digest(path: Path) -> str | None:
    try:
        with open(path, "rb") as handle:
            return hashlib.file_digest(handle, "sha256").hexdigest()
    except OSError:
        return None


async def _same_content(db: AsyncSession, project_id: str, size: int, digest: str) -> File | None:
    """A source of the project with exactly this content that is usable or being processed."""
    result = await db.execute(
        select(File).where(
            File.project_id == project_id,
            File.file_size == size,
            File.status.in_(["ready", *ACTIVE_FILE_STATUSES]),
        )
    )
    for candidate in result.scalars():
        if await asyncio.to_thread(_file_digest, _resolve_db_file_path(candidate)) == digest:
            return candidate
    return None


@router.post("", response_model=FileResponse, status_code=status.HTTP_201_CREATED)
async def upload_file(
    project_id: str,
    file: UploadFile,
    request: Request,
    output_language: str | None = Form(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    await require_project(db, project_id, current_user)

    # A backslash separates folders on Windows, so the name is what follows the last one.
    sent_name = (file.filename or "").replace("\\", "/")
    clean_filename = unicodedata.normalize("NFC", Path(sent_name).name or "document.txt")
    ext = Path(clean_filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=ui_msg("upload_unsupported", ext=ext),
        )

    if clean_filename.startswith("~$") or clean_filename.lower() in {
        ".ds_store", "thumbs.db", "desktop.ini",
    }:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=ui_msg("upload_system_file"),
        )

    if ext.lstrip(".") in TEXT_EXTENSIONS:
        sample = await file.read(8192)
        await file.seek(0)
        if not sample:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=ui_msg("upload_empty"),
            )
        if looks_like_binary(sample):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=ui_msg("upload_binary"),
            )

    try:
        project_dir = safe_join(UPLOAD_DIR, project_id)
        project_dir.mkdir(parents=True, exist_ok=True)
        dest = _reserve_upload_path(project_dir, clean_filename)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=ui_msg("upload_bad_name"),
        )

    file_size = 0
    digest = hashlib.sha256()
    try:
        async with aiofiles.open(dest, "wb") as f:
            while chunk := await file.read(UPLOAD_CHUNK_SIZE):
                file_size += len(chunk)
                digest.update(chunk)
                await f.write(chunk)

        if file_size == 0:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=ui_msg("upload_empty"),
            )
        existing = await _same_content(db, project_id, file_size, digest.hexdigest())
        if existing is not None:
            # The same text twice would fill the search results with doubles.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=ui_msg("upload_duplicate", name=existing.file_name),
            )
    except BaseException:
        # Refused, failed or cancelled: do not leave a file without a record behind.
        dest.unlink(missing_ok=True)
        raise

    db_file = File(
        project_id=project_id,
        file_name=clean_filename,
        file_path=to_portable_path(dest),
        file_type=_file_type(clean_filename),
        file_size=file_size,
        status="pending",
        processing_current=0,
        processing_total=None,
        processing_message=None,
    )
    db.add(db_file)
    await db.commit()
    await db.refresh(db_file)

    redis = request.app.state.redis
    if redis is None:
        await db.refresh(db_file)
        return db_file

    job = await redis.enqueue_job("parse_file_task", db_file.id, output_language)
    db_file.job_id = job.job_id
    await db.commit()
    await db.refresh(db_file)

    return db_file


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    project_id: str,
    file_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    db_file = await _get_file_or_404(db, file_id, current_user, project_id)
    await _delete_file(db, db_file, request)


file_router = APIRouter(prefix="/files", tags=["files"])


class FileUpdateRequest(BaseModel):
    file_name: str


@file_router.put("/{file_id}")
async def update_file(
    file_id: str,
    body: FileUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    db_file = await _get_file_or_404(db, file_id, current_user)
    name = " ".join(body.file_name.split())
    if not name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=ui_msg("upload_bad_name"))
    db_file.file_name = name[:255]
    await db.commit()
    await db.refresh(db_file)
    return {
        "id": db_file.id,
        "file_name": db_file.file_name,
        "status": db_file.status,
    }


@file_router.post("/status/batch")
async def get_files_status_batch(
    file_ids: list[str] = Body(..., embed=True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    if not file_ids:
        return {"files": []}
    result = await db.execute(
        select(
            File.id,
            File.status,
            File.error_message,
            File.processing_current,
            File.processing_total,
            File.processing_message,
        )
        .join(Project, File.project_id == Project.id)
        .where(File.id.in_(file_ids), Project.owner_user_id == current_user.id)
    )
    files = [
        {
            "id": row.id,
            "status": row.status,
            "error_message": row.error_message,
            "processing_current": row.processing_current,
            "processing_total": row.processing_total,
            "processing_message": row.processing_message,
        }
        for row in result.all()
    ]
    return {"files": files}


@file_router.get("/{file_id}", response_model=FileResponse)
async def get_file_by_id(
    file_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    return await _get_file_or_404(db, file_id, current_user)


@file_router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file_by_id(
    file_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    db_file = await _get_file_or_404(db, file_id, current_user)
    await _delete_file(db, db_file, request)


class FileIdsRequest(BaseModel):
    file_ids: list[str]


async def _owned_files(db: AsyncSession, file_ids: list[str], current_user: User) -> list[File]:
    ids = list(dict.fromkeys(i for i in file_ids if i))[:MAX_BATCH_FILES]
    if not ids:
        return []
    result = await db.execute(
        select(File)
        .join(Project, File.project_id == Project.id)
        .where(File.id.in_(ids), Project.owner_user_id == current_user.id)
    )
    return list(result.scalars().all())


@file_router.post("/{file_id}/cancel")
async def cancel_file_processing(
    file_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    db_file = await _get_file_or_404(db, file_id, current_user)
    stopped = await _stop_file_processing(request, db, db_file)
    return {"id": db_file.id, "status": db_file.status, "stopped": stopped}


@file_router.post("/cancel/batch")
async def cancel_files_processing(
    body: FileIdsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    stopped: list[str] = []
    for db_file in await _owned_files(db, body.file_ids, current_user):
        if await _stop_file_processing(request, db, db_file):
            stopped.append(db_file.id)
    return {"stopped": stopped}


@file_router.post("/delete/batch")
async def delete_files_batch(
    body: FileIdsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    owned = await _owned_files(db, body.file_ids, current_user)
    # Stop every running parse first so the deletions below do not wait on each other.
    for db_file in owned:
        await _stop_file_processing(request, db, db_file)
    queue = _local_queue(request)
    if queue is not None:
        await asyncio.gather(*(queue.wait_job(f.job_id, timeout=8.0) for f in owned if f.job_id))
    deleted: list[str] = []
    for db_file in owned:
        await db.refresh(db_file)
        await _delete_file(db, db_file, request)
        deleted.append(db_file.id)
    return {"deleted": deleted}


class NameSuggestionRequest(BaseModel):
    output_language: str | None = None


@file_router.post("/{file_id}/name-suggestion")
async def suggest_file_name(
    file_id: str,
    body: NameSuggestionRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Suggest "Author - Year - Title" from the file name and opening pages. Renames nothing."""
    from models.block import Block
    from services.source_naming import suggest_source_name

    db_file = await _get_file_or_404(db, file_id, current_user)
    if db_file.status != "ready":
        raise HTTPException(status_code=400, detail=ui_msg("file_not_ready"))

    rows = (
        await db.execute(
            select(Block.content)
            .where(Block.file_id == db_file.id)
            .order_by(Block.block_index.asc())
            .limit(80)
        )
    ).scalars().all()
    opening, length = [], 0
    for text in rows:
        if not text:
            continue
        opening.append(text)
        length += len(text)
        if length > 6000:
            break

    language = (body.output_language if body else None) or "Turkish"
    try:
        suggestion = await suggest_source_name(
            file_name=db_file.file_name,
            opening_text="\n".join(opening),
            output_language=language,
            user_id=current_user.id,
        )
    except RuntimeError:
        raise HTTPException(status_code=503, detail=ui_msg("llm_not_configured"))
    return {"id": db_file.id, "file_name": db_file.file_name, **suggestion}


class FileReprocessRequest(BaseModel):
    output_language: str | None = None


@file_router.post("/{file_id}/reprocess", response_model=FileResponse)
async def reprocess_file(
    file_id: str,
    request: Request,
    body: FileReprocessRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """Re-embed a ready file from stored segments, or parse a stopped/failed file again from the start."""
    db_file = await _get_file_or_404(db, file_id, current_user)
    if db_file.status not in STOPPABLE_TO_RETRY_STATUSES:
        raise HTTPException(status_code=409, detail=ui_msg("file_not_reprocessable"))
    redis = request.app.state.redis
    if redis is None:
        raise HTTPException(status_code=503, detail=ui_msg("queue_unavailable_file"))
    from sqlalchemy import func
    from sqlalchemy.exc import OperationalError
    from models.segment import Segment

    # This endpoint reads (SELECT count) and then writes in the same transaction. Under WAL,
    # a read snapshot that is upgraded to a write can fail immediately with SQLITE_BUSY_SNAPSHOT
    # (busy_timeout does not apply), so retry the read+write unit briefly instead of returning 500.
    import asyncio

    task_name = ""
    for attempt in range(3):
        try:
            seg_count_res = await db.execute(
                select(func.count()).select_from(Segment).where(Segment.file_id == db_file.id)
            )
            has_segments = (seg_count_res.scalar() or 0) > 0
            task_name = "reembed_file_task" if has_segments else "parse_file_task"
            db_file.status = "pending"
            db_file.error_message = None
            db_file.processing_current = 0
            db_file.processing_total = None
            db_file.processing_message = None
            await db.commit()
            break
        except OperationalError as exc:
            await db.rollback()
            if attempt == 2 or "locked" not in str(exc).lower():
                raise
            await asyncio.sleep(0.05 * (attempt + 1))
            db_file = await _get_file_or_404(db, file_id, current_user)
            if db_file.status not in STOPPABLE_TO_RETRY_STATUSES:
                raise HTTPException(status_code=409, detail=ui_msg("file_not_reprocessable"))
    output_language = (
        (body.output_language if body else None)
        or db_file.output_language
        or _request_output_language()
    )
    job = await redis.enqueue_job(task_name, db_file.id, output_language)
    db_file.job_id = job.job_id
    await db.commit()
    await db.refresh(db_file)
    return db_file


@file_router.get("/{file_id}/content")
async def get_file_content(
    file_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    from models.segment import Segment
    from models.block import Block
    from sqlalchemy import select, asc

    db_file = await _get_file_or_404(db, file_id, current_user)

    if db_file.status != "ready":
        raise HTTPException(status_code=400, detail=ui_msg("file_not_ready"))

    result = await db.execute(
        select(Block)
        .where(Block.file_id == file_id)
        .order_by(asc(Block.block_index))
    )
    blocks = result.scalars().all()

    result = await db.execute(
        select(Segment)
        .where(Segment.file_id == file_id)
        .order_by(asc(Segment.segment_index))
    )
    segments_raw = result.scalars().all()
    serialized_blocks = [
        {
            "block_id": b.block_id,
            "block_type": b.block_type,
            "content": b.content,
            "page": b.page,
            "extra": b.get_extra(),
        }
        for b in blocks
    ]

    is_audio = (db_file.file_type or "").lower() in AUDIO_EXTENSIONS
    block_by_id = {b["block_id"]: b for b in serialized_blocks}
    segments = []
    for s in segments_raw:
        block_ids = json.loads(s.block_ids) if s.block_ids else []
        item = {
            "segment_id": s.id,
            "block_ids": block_ids,
            "summary": s.summary or "",
        }
        if is_audio:
            starts = []
            ends = []
            for block_id in block_ids:
                extra = (block_by_id.get(block_id) or {}).get("extra") or {}
                start = _int_or_none(extra.get("time_start"))
                end = _int_or_none(extra.get("time_end"))
                if start is not None:
                    starts.append(start)
                if end is not None:
                    ends.append(end)
            if starts and ends:
                item["time_start"] = min(starts)
                item["time_end"] = max(ends)
                item["time_range"] = _format_audio_time_range(item["time_start"], item["time_end"])
        segments.append(item)

    keywords = []
    if db_file.keywords:
        try:
            parsed_keywords = json.loads(db_file.keywords)
            if isinstance(parsed_keywords, list):
                keywords = parsed_keywords
        except (json.JSONDecodeError, TypeError):
            keywords = []

    response = {
        "file_id": file_id,
        "file_name": db_file.file_name,
        "summary": db_file.summary or "",
        "keywords": keywords,
        "blocks": serialized_blocks,
        "segments": segments
    }

    if is_audio:
        audio_starts = []
        audio_ends = []
        speakers = set()
        for block in serialized_blocks:
            extra = block.get("extra") or {}
            start = _int_or_none(extra.get("time_start"))
            end = _int_or_none(extra.get("time_end"))
            speaker = _int_or_none(extra.get("speaker"))
            if start is not None:
                audio_starts.append(start)
            if end is not None:
                audio_ends.append(end)
            if speaker is not None:
                speakers.add(speaker)
        response["audio_meta"] = {
            "duration_ms": max(audio_ends) if audio_ends else 0,
            "start_ms": min(audio_starts) if audio_starts else 0,
            "speaker_count": len(speakers),
        }

    return response


@file_router.get("/{file_id}/content/pages")
async def get_file_pages(
    file_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    from models.segment import Segment
    from models.block import Block
    from sqlalchemy import select, asc, func

    db_file = await _get_file_or_404(db, file_id, current_user)

    if db_file.status != "ready":
        raise HTTPException(status_code=400, detail=ui_msg("file_not_ready"))

    result = await db.execute(
        select(func.count())
        .select_from(Block)
        .where(Block.file_id == file_id, Block.page > 0)
    )
    has_page_info = (result.scalar() or 0) > 0

    is_pdf = db_file.file_type == "pdf"
    has_pages = has_page_info or is_pdf

    if not has_pages:
        return {
            "file_id": file_id,
            "file_name": db_file.file_name,
            "file_type": db_file.file_type,
            "has_pages": False,
            "total_pages": 0,
            "pages": [],
            "segments": [],
            "blocks": [],
        }

    result = await db.execute(
        select(Block.page, func.count().label("block_count"))
        .where(Block.file_id == file_id, Block.page > 0)
        .group_by(Block.page)
        .order_by(asc(Block.page))
    )
    page_list = [{"page": row.page, "block_count": row.block_count} for row in result.all()]

    result = await db.execute(
        select(func.max(Block.page))
        .where(Block.file_id == file_id)
    )
    total_pages = result.scalar() or 0

    if is_pdf and total_pages == 0:
        result = await db.execute(
            select(func.count()).select_from(Block).where(Block.file_id == file_id)
        )
        block_count = result.scalar() or 0

        total_pages = await asyncio.to_thread(_get_pdf_page_count_sync, str(_resolve_db_file_path(db_file)))
        if total_pages == 0:
            total_pages = 1

        if total_pages > 0 and not page_list:
            page_list = [{"page": 1, "block_count": block_count}]

    if total_pages == 0:
        result = await db.execute(
            select(func.count()).select_from(Block).where(Block.file_id == file_id)
        )
        block_count = result.scalar() or 0
        if block_count > 0:
            total_pages = 1
            page_list = [{"page": 1, "block_count": block_count}]

    # Page navigation and page-scoped segments are a PDF preview concern.
    # HTML/TXT previews render the flat content payload, so avoid shipping
    # thousands of segment rows just to expose printed page metadata.
    if not is_pdf:
        return {
            "file_id": file_id,
            "file_name": db_file.file_name,
            "file_type": db_file.file_type,
            "has_pages": bool(page_list),
            "total_pages": total_pages,
            "pages": page_list,
            "segments": [],
            "blocks": [],
        }

    result = await db.execute(
        select(Segment)
        .where(Segment.file_id == file_id)
        .order_by(asc(Segment.segment_index))
    )
    segments_raw = result.scalars().all()
    segments = [
        {
            "segment_id": s.id,
            "block_ids": json.loads(s.block_ids) if s.block_ids else [],
            "summary": s.summary or "",
        }
        for s in segments_raw
    ]

    result = await db.execute(
        select(Block.block_id, Block.page, Block.extra)
        .where(Block.file_id == file_id)
        .order_by(asc(Block.page), asc(Block.block_index))
    )
    image_blocks = []
    for row in result.all():
        extra = None
        if row.extra:
            try:
                extra = json.loads(row.extra) if isinstance(row.extra, str) else row.extra
            except (json.JSONDecodeError, TypeError):
                extra = None

        if not isinstance(extra, dict) or not extra.get("is_image"):
            continue

        extra = dict(extra)
        if extra.get("image_index") is None:
            continue

        image_blocks.append({
            "block_id": row.block_id,
            "page": row.page or 0,
            "extra": extra,
        })

    return {
        "file_id": file_id,
        "file_name": db_file.file_name,
        "file_type": db_file.file_type,
        "has_pages": True,
        "total_pages": total_pages,
        "pages": page_list,
        "segments": segments,
        "blocks": image_blocks,
    }


@file_router.get("/{file_id}/raw")
async def get_file_raw(
    file_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    db_file = await _get_file_or_404(db, file_id, current_user)

    file_path = _resolve_db_file_path(db_file)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail=ui_msg("file_missing_on_disk"))

    content_type = "application/octet-stream"
    if db_file.file_type == "pdf":
        content_type = "application/pdf"
    elif db_file.file_type == "docx":
        content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    elif db_file.file_type in ("txt", "md", "markdown"):
        content_type = "text/plain; charset=utf-8"
    elif db_file.file_type in ("htm", "html"):
        # Serve uploaded HTML as plain text and as a download. Rendering it from the API
        # origin would let a malicious upload run scripts against the app.
        content_type = "text/plain; charset=utf-8"
    elif db_file.file_type == "wav":
        content_type = "audio/wav"
    elif db_file.file_type == "mp3":
        content_type = "audio/mpeg"
    elif db_file.file_type == "m4a":
        content_type = "audio/mp4"

    from urllib.parse import quote

    encoded_filename = quote(db_file.file_name, safe="")

    disposition = "attachment" if db_file.file_type in ("htm", "html") else "inline"
    return FastAPIFileResponse(
        path=str(file_path),
        media_type=content_type,
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{encoded_filename}"
        }
    )


@file_router.get("/{file_id}/preview")
async def preview_file(
    file_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user_query_or_header),
):
    from fastapi.responses import FileResponse

    db_file = await _get_file_or_404(db, file_id, current_user)

    file_path = _resolve_db_file_path(db_file)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail=ui_msg("file_missing_on_disk"))

    mime_types = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "wav": "audio/wav",
        "mp3": "audio/mpeg",
        "m4a": "audio/mp4",
    }
    if db_file.file_type in mime_types:
        media_type = mime_types[db_file.file_type]
        return FileResponse(str(file_path), media_type=media_type)

    raise HTTPException(status_code=400, detail="Preview only available for image and audio files")


@file_router.get("/{file_id}/images/{image_index}/preview")
async def preview_embedded_image(
    file_id: str,
    image_index: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user_query_or_header),
):
    from fastapi.responses import FileResponse
    from models.block import Block
    from sqlalchemy import asc
    import mimetypes

    if image_index < 0:
        raise HTTPException(status_code=400, detail="Invalid image index")

    db_file = await _get_file_or_404(db, file_id, current_user)
    try:
        image_dir = safe_join(_resolve_db_file_path(db_file).parent, "images", file_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Images not found")
    if not image_dir.is_dir():
        raise HTTPException(status_code=404, detail="Images not found")

    result = await db.execute(
        select(Block.block_id, Block.extra)
        .where(Block.file_id == file_id)
        .order_by(asc(Block.block_index))
    )
    target_extra = None
    for row in result.all():
        extra = None
        if row.extra:
            try:
                extra = json.loads(row.extra) if isinstance(row.extra, str) else row.extra
            except (json.JSONDecodeError, TypeError):
                extra = None

        if not isinstance(extra, dict) or not extra.get("is_image"):
            continue

        extra = dict(extra)
        current_index = extra.get("image_index")
        if current_index is None:
            continue

        try:
            current_index_int = int(current_index)
        except (TypeError, ValueError):
            continue

        if current_index_int == image_index:
            target_extra = extra
            break

    if target_extra is None:
        raise HTTPException(status_code=404, detail="Image not found")

    allowed_extensions = {"jpg", "jpeg", "png", "gif", "webp", "bmp"}
    image_name = target_extra.get("image_name") or target_extra.get("img_name")
    if not image_name:
        raise HTTPException(status_code=404, detail="Image metadata missing")

    try:
        image_path = safe_join(image_dir, Path(str(image_name)).name)
    except ValueError:
        raise HTTPException(status_code=404, detail="Image file not found")
    if not image_path.is_file() or image_path.suffix.lower().lstrip(".") not in allowed_extensions:
        raise HTTPException(status_code=404, detail="Image file not found")

    media_type = mimetypes.guess_type(str(image_path))[0] or "application/octet-stream"
    return FileResponse(str(image_path), media_type=media_type)


@file_router.post("/{file_id}/blocks/bbox")
async def get_blocks_bbox(
    file_id: str,
    block_ids: list[str] = Body(..., embed=True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    from models.block import Block
    from sqlalchemy import select

    db_file = await _get_file_or_404(db, file_id, current_user)

    if not block_ids:
        return {
            "file_id": file_id,
            "file_type": db_file.file_type,
            "blocks": {}
        }

    result = await db.execute(
        select(Block.block_id, Block.page, Block.extra)
        .where(Block.file_id == file_id, Block.block_id.in_(block_ids))
    )
    blocks = result.all()

    blocks_info = {}
    for row in blocks:
        bbox = None
        if row.extra:
            try:
                extra = json.loads(row.extra) if isinstance(row.extra, str) else row.extra
                bbox = extra.get("bbox")
            except (json.JSONDecodeError, AttributeError):
                pass

        blocks_info[row.block_id] = {
            "page": row.page or 0,
            "bbox": bbox
        }

    return {
        "file_id": file_id,
        "file_type": db_file.file_type,
        "blocks": blocks_info
    }


@file_router.post("/{file_id}/blocks/find-by-position")
async def find_block_by_position(
    file_id: str,
    data: dict = Body(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    from models.block import Block
    from sqlalchemy import select, and_

    db_file = await _get_file_or_404(db, file_id, current_user)

    page = data.get("page")
    x = data.get("x")
    y = data.get("y")

    if page is None or x is None or y is None:
        raise HTTPException(status_code=400, detail="Missing required parameters: page, x, y")

    result = await db.execute(
        select(Block)
        .where(
            and_(
                Block.file_id == file_id,
                Block.page == page
            )
        )
    )
    blocks = result.scalars().all()

    for block in blocks:
        if not block.extra:
            continue

        try:
            extra = json.loads(block.extra) if isinstance(block.extra, str) else block.extra
            bbox = extra.get("bbox")
            if not bbox or len(bbox) != 4:
                continue

            x1, y1, x2, y2 = bbox
            if x1 <= x <= x2 and y1 <= y <= y2:
                return {
                    "found": True,
                    "block": {
                        "block_id": block.block_id,
                        "content": block.content[:500] if block.content else "",
                        "page": block.page,
                        "bbox": bbox
                    }
                }
        except (json.JSONDecodeError, AttributeError, TypeError):
            continue

    return {"found": False, "block": None}


@file_router.post("/{file_id}/blocks/location")
async def get_blocks_location(
    file_id: str,
    block_ids: list[str] = Body(..., embed=True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    from models.block import Block
    from sqlalchemy import select

    db_file = await _get_file_or_404(db, file_id, current_user)

    if not block_ids:
        return {
            "file_id": file_id,
            "blocks": {}
        }

    result = await db.execute(
        select(Block.block_id, Block.page, Block.block_index)
        .where(Block.file_id == file_id, Block.block_id.in_(block_ids))
    )
    blocks = result.all()

    blocks_info = {}
    for row in blocks:
        blocks_info[row.block_id] = {
            "page": row.page or 0,
            "block_index": row.block_index or 0,
            "exists": True
        }

    for bid in block_ids:
        if bid not in blocks_info:
            blocks_info[bid] = {"page": 0, "block_index": 0, "exists": False}

    return {
        "file_id": file_id,
        "blocks": blocks_info
    }


@file_router.get("/{file_id}/image-info")
async def get_image_info(
    file_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    from models.image import Image
    from sqlalchemy import select, asc

    db_file = await _get_file_or_404(db, file_id, current_user)

    IMAGE_TYPES = {"jpg", "jpeg", "png"}
    if db_file.file_type not in IMAGE_TYPES:
        raise HTTPException(status_code=400, detail=ui_msg("not_an_image"))

    if db_file.status != "ready":
        raise HTTPException(status_code=400, detail=ui_msg("file_not_ready"))

    result = await db.execute(
        select(Image)
        .where(Image.file_id == file_id)
        .order_by(asc(Image.image_index))
    )
    images = result.scalars().all()

    return {
        "file_id": file_id,
        "file_name": db_file.file_name,
        "file_type": db_file.file_type,
        "images": [img.to_dict() for img in images],
    }
