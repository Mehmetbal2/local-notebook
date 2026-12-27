import asyncio
import json
import logging
import sqlite3
from contextlib import closing
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

from kosong.tooling import CallableTool2, ToolOk, ToolError, ToolReturnValue
from agent.tools.image_location import get_pdf_image_location
from utils.errors import user_error_message

logger = logging.getLogger("tool.query_kb")


class CitationState:

    def __init__(self):
        self.project_id: str = ""
        self.file_ids: Optional[list[str]] = None
        self.citation_counter: int = 0
        self.citations_map: dict = {}
        self.segment_to_citation: dict[str, str] = {}
        self.image_to_citation: dict[str, str] = {}
        self.workflow_id: str = ""
        self.current_step_id: str = ""
        self.current_feature_id: str = ""
        self.depends_on: list[str] = []
        self.workflow_citation_to_local: dict[str, str] = {}



class QueryKBParams(BaseModel):
    query: str = Field(description="Search query describing the information you want to find.")
    num: int = Field(default=8, description="Number of results to return (1-20). Default is 8.")
    file_names: Optional[list[str]] = Field(
        default=None,
        description=(
            "Optional list of file names to restrict the search to. "
            "If omitted, search all files available in the current scope."
        ),
    )
    include_images: bool = Field(
        default=True,
        description="Whether to search images as well. Default is True.",
    )

    @field_validator("num", mode="after")
    @classmethod
    def limit_num(cls, v: int) -> int:
        return min(20, max(1, v))

    @field_validator("file_names", mode="before")
    @classmethod
    def parse_file_names(cls, v):
        if isinstance(v, str):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    return parsed
            except json.JSONDecodeError:
                pass
            return [v]
        return v


class QueryKnowledgeBaseTool(CallableTool2[QueryKBParams]):
    name: str = "query_knowledge_base"
    description: str = (
        "Search the knowledge base by meaning and by keywords (exact names, terms and numbers "
        "are matched too) and return relevant text "
        "summaries, image summaries, and citation markers. All factual content "
        "must be grounded in this tool's results and cited with `[citation_X]`."
    )
    params: type[QueryKBParams] = QueryKBParams

    def __init__(self, citation_state: Optional[CitationState] = None):
        super().__init__()
        self.state = citation_state or CitationState()

    async def __call__(self, params: QueryKBParams) -> ToolReturnValue:
        query = params.query.strip()
        if not query:
            return ToolError(message="query must not be empty")

        num = params.num
        file_names = params.file_names
        include_images = params.include_images
        state = self.state

        file_ids = state.file_ids
        if file_names:
            resolved_ids = await asyncio.to_thread(
                self._resolve_file_ids_by_name, state.project_id, file_names
            )
            if not resolved_ids:
                return ToolError(message=f"Files not found: {', '.join(file_names)}")
            if file_ids:
                # Never widen the search beyond the sources the user selected.
                allowed = set(file_ids)
                file_ids = [fid for fid in resolved_ids if fid in allowed]
                if not file_ids:
                    return ToolError(
                        message=(
                            f"Not among the selected sources: {', '.join(file_names)}. "
                            "Search without file_names, or use list_files to see the selected sources."
                        )
                    )
            else:
                file_ids = resolved_ids

        text_hits, image_hits, problem = await self._find(query, num, include_images, file_ids or None)
        if problem and not text_hits:
            return ToolError(message=problem)

        if not text_hits and not image_hits:
            return ToolOk(output=json.dumps([{"message": "No relevant content found"}], ensure_ascii=False))

        results: list[dict[str, Any]] = []

        if text_hits:
            results.append({"_type": "text_results", "count": len(text_hits)})
            text_results = self._add_text_citations(text_hits, state)
            results.extend(text_results)
        
        if image_hits:
            results.append({"_type": "image_results", "count": len(image_hits)})
            image_results = self._add_image_citations(image_hits, state)
            results.extend(image_results)

        callable_params = {}
        text_citation_ids = [r["citation_id"] for r in results if r.get("type") == "text" and "citation_id" in r]
        if text_citation_ids:
            callable_params["read_segments(citation_ids)"] = text_citation_ids
        image_ids = [r["image_id"] for r in results if r.get("type") == "image" and "image_id" in r]
        if image_ids:
            callable_params["ask_image(image_id)"] = image_ids
        if callable_params:
            results.append({"_callable_params": callable_params})

        results.append({
            "_hint": (
                "These results contain summaries only. To retrieve complete original "
                "text, call read_segments with citation_ids. For deeper image "
                "analysis, call ask_image with image_id. All citations must use the "
                "full `[citation_X]` format, and unsupported content must not be fabricated."
            )
        })
        if problem:
            results.append({"_note": f"{problem} Only keyword matches are listed; try other words if they do not fit."})

        output = json.dumps(results, ensure_ascii=False)
        logger.info(f"[query_kb] query={query!r} text_hits={len(text_hits)} image_hits={len(image_hits)} citations_total={state.citation_counter}")
        return ToolOk(output=output)

    async def _find(
        self, query: str, num: int, include_images: bool, file_ids: Optional[list[str]]
    ) -> tuple[list[dict], list[dict], str]:
        """(text hits, image hits, problem): meaning-based and keyword search, merged.

        When the embedding service is down the keyword matches are still returned, with the problem.
        """
        from services import keyword_search, vector_service
        from services.embedding_service import embed_single

        project_id = self.state.project_id
        problem = ""

        async def by_meaning() -> tuple[list[dict], list[dict]]:
            vector = await embed_single(query)
            texts = await asyncio.to_thread(vector_service.search, project_id, vector, file_ids, max(num, 12))
            images = (
                await asyncio.to_thread(vector_service.search_images, project_id, vector, file_ids, max(3, num // 2))
                if include_images else []
            )
            return texts, images

        meaning, keywords = await asyncio.gather(
            by_meaning(),
            asyncio.to_thread(keyword_search.search, project_id, query, file_ids),
            return_exceptions=True,
        )
        for outcome in (meaning, keywords):
            if isinstance(outcome, BaseException) and not isinstance(outcome, Exception):
                raise outcome  # cancelled
        if isinstance(keywords, Exception):
            logger.warning("Keyword search failed; using vector search only", exc_info=keywords)
            keywords = []
        vector_hits: list[dict] = []
        image_hits: list[dict] = []
        if isinstance(meaning, Exception):
            logger.warning("Vector search failed", exc_info=meaning)
            problem = user_error_message(meaning)
        else:
            vector_hits, image_hits = meaning

        by_id = {hit["segment_id"]: hit for hit in vector_hits}
        ranked = keyword_search.fuse(list(by_id), keywords, num)
        saved = await asyncio.to_thread(self._load_segments, ranked)
        # The database knows the current text and file name (a source may have been renamed or deleted).
        text_hits = [saved[i] for i in ranked if i in saved] if saved is not None else [
            by_id[i] for i in ranked if i in by_id
        ]
        return text_hits, image_hits, problem

    @staticmethod
    def _load_segments(segment_ids: list[str]) -> Optional[dict[str, dict]]:
        """The passages with their file's current name and type; None when the database cannot be read."""
        from paths import get_sqlite_db_path

        if not segment_ids:
            return {}
        try:
            with closing(sqlite3.connect(get_sqlite_db_path(), timeout=10)) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(
                    "SELECT s.id, s.file_id, s.segment_index, s.content, s.summary, s.block_ids, "
                    "f.file_name, f.file_type FROM segments s JOIN files f ON f.id = s.file_id "
                    f"WHERE s.id IN ({','.join('?' * len(segment_ids))})",
                    segment_ids,
                ).fetchall()
                hits = {}
                for row in rows:
                    hits[row["id"]] = {
                        "segment_id": row["id"],
                        "file_id": row["file_id"],
                        "file_name": row["file_name"],
                        "segment_index": row["segment_index"],
                        "content": row["content"] or "",
                        "summary": row["summary"] or "",
                        "audio_meta": (
                            QueryKnowledgeBaseTool._audio_meta(conn, row["file_id"], row["block_ids"])
                            if (row["file_type"] or "").lower() in {"wav", "mp3", "m4a"} else {}
                        ),
                    }
                return hits
        except sqlite3.Error:
            logger.exception("Could not load passages from the database")
            return None

    @staticmethod
    def _resolve_file_ids_by_name(project_id: str, file_names: list[str]) -> list[str]:
        from paths import get_sqlite_db_path
        db_path = get_sqlite_db_path()
        try:
            conn = sqlite3.connect(db_path)
            placeholders = ",".join("?" * len(file_names))
            rows = conn.execute(
                f"SELECT id FROM files WHERE project_id = ? AND file_name IN ({placeholders})",
                [project_id] + file_names,
            ).fetchall()
            conn.close()
            return [row[0] for row in rows]
        except Exception:
            return []

    @staticmethod
    def _add_text_citations(hits: list[dict], state: CitationState) -> list[dict]:
        results = []
        for hit in hits:
            segment_id = hit["segment_id"]
            file_name = hit.get("file_name", "")
            content = hit.get("content", "")
            summary = hit.get("summary") or (content[:150] + "..." if len(content) > 150 else content)
            audio_meta = hit.get("audio_meta") or {}

            if segment_id in state.segment_to_citation:
                existing_id = state.segment_to_citation[segment_id]
                if audio_meta and existing_id in state.citations_map:
                    state.citations_map[existing_id].update(audio_meta)
                reused = {
                    "citation_id": f"[{existing_id}]",
                    "file_name": file_name,
                    "summary": summary,
                    "type": "text",
                    "_reused": True,
                }
                if audio_meta:
                    reused["time_range"] = audio_meta.get("time_range", "")
                results.append(reused)
                continue

            citation_id = f"citation_{state.citation_counter}"
            state.citations_map[citation_id] = {
                "type": "segment",
                "segment_id": segment_id,
                "file_id": hit["file_id"],
                "file_name": file_name,
                "segment_index": hit["segment_index"],
                "content": content[:300] + "..." if len(content) > 300 else content,
                "summary": summary,
                **audio_meta,
            }
            state.segment_to_citation[segment_id] = citation_id
            state.citation_counter += 1

            item = {
                "citation_id": f"[{citation_id}]",
                "file_name": file_name,
                "summary": summary,
                "type": "text",
            }
            if audio_meta:
                item["time_range"] = audio_meta.get("time_range", "")
            results.append(item)

        return results

    @staticmethod
    def _audio_meta(conn: sqlite3.Connection, file_id: str, block_ids_json: Optional[str]) -> dict:
        """Where in the recording a passage is spoken."""
        try:
            block_ids = json.loads(block_ids_json) if block_ids_json else []
            if not block_ids:
                return {}
            rows = conn.execute(
                f"SELECT extra FROM blocks WHERE file_id = ? AND block_id IN ({','.join('?' * len(block_ids))})",
                [file_id, *block_ids],
            ).fetchall()

            starts = []
            ends = []
            speakers = set()
            for row in rows:
                try:
                    extra = json.loads(row["extra"]) if row["extra"] else {}
                except (json.JSONDecodeError, TypeError):
                    extra = {}
                if not isinstance(extra, dict):
                    continue
                start = QueryKnowledgeBaseTool._int_or_none(extra.get("time_start"))
                end = QueryKnowledgeBaseTool._int_or_none(extra.get("time_end"))
                speaker = QueryKnowledgeBaseTool._int_or_none(extra.get("speaker"))
                if start is not None:
                    starts.append(start)
                if end is not None:
                    ends.append(end)
                if speaker is not None:
                    speakers.add(speaker)

            if not starts or not ends:
                return {}

            start_ms = min(starts)
            end_ms = max(ends)
            return {
                "media_type": "audio",
                "time_start": start_ms,
                "time_end": end_ms,
                "time_range": QueryKnowledgeBaseTool._format_audio_time_range(start_ms, end_ms),
                "speaker_count": len(speakers),
            }
        except (sqlite3.Error, ValueError, TypeError):
            return {}

    @staticmethod
    def _int_or_none(value) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _format_audio_time_range(start_ms: int, end_ms: int) -> str:
        return (
            f"{QueryKnowledgeBaseTool._format_audio_time(start_ms)}-"
            f"{QueryKnowledgeBaseTool._format_audio_time(end_ms)}"
        )

    @staticmethod
    def _format_audio_time(ms: int) -> str:
        total_seconds = max(0, int(ms or 0) // 1000)
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60
        if hours:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        return f"{minutes:02d}:{seconds:02d}"

    @staticmethod
    def _add_image_citations(hits: list[dict], state: CitationState) -> list[dict]:
        results = []
        for hit in hits:
            image_id = hit["image_id"]
            file_name = hit.get("file_name", "")
            description = hit.get("description", "")
            summary = description[:150] + "..." if len(description) > 150 else description

            if image_id in state.image_to_citation:
                existing_id = state.image_to_citation[image_id]
                image_index = QueryKnowledgeBaseTool._int_or_none(hit.get("image_index"))
                if image_index is not None and existing_id in state.citations_map:
                    state.citations_map[existing_id].update(
                        get_pdf_image_location(hit["file_id"], image_index)
                    )
                results.append({
                    "citation_id": f"[{existing_id}]",
                    "file_name": file_name,
                    "summary": f"[Image] {summary}",
                    "type": "image",
                    "_reused": True,
                })
                continue

            citation_id = f"citation_{state.citation_counter}"
            image_index = QueryKnowledgeBaseTool._int_or_none(hit.get("image_index"))
            image_location = (
                get_pdf_image_location(hit["file_id"], image_index)
                if image_index is not None
                else {}
            )
            state.citations_map[citation_id] = {
                "type": "image",
                "image_id": image_id,
                "file_id": hit["file_id"],
                "file_name": file_name,
                "image_index": hit["image_index"],
                "description": description[:300] + "..." if len(description) > 300 else description,
                "summary": summary,
                **image_location,
            }
            state.image_to_citation[image_id] = citation_id
            state.citation_counter += 1

            results.append({
                "citation_id": f"[{citation_id}]",
                "image_id": image_id,
                "file_name": file_name,
                "summary": f"[Image] {summary}",
                "type": "image",
            })

        return results
