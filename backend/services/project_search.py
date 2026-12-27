"""Search inside a project's sources, notes and results.

Matching ignores case and diacritics, so "maverdi" finds "Mâverdî", "ibnu'l"
finds "İbnü’l" and an Arabic word matches with or without its vowel marks.
Every word of the query must occur in the same block (paragraph) or note.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import unicodedata
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from utils.loop_slots import loop_slots

SNIPPET_CHARS = 180
MAX_SNIPPETS = 3
MAX_QUERY_WORDS = 8

# Apostrophes and transliteration marks (ʿayn, hamza) are dropped so "ibnul" ≈ "İbnü’l".
_DROP = {ord(c): None for c in "’'`´ʿʾʼ‘"}
_SPECIAL = {ord("ı"): "i", ord("ß"): "ss", ord("ـ"): None}  # dotless i, sharp s, Arabic tatweel


_DROP_PATTERN = re.compile("[" + "".join(re.escape(chr(c)) for c in _DROP) + "ـ]+")


def _fold_char(ch: str) -> str:
    if ord(ch) in _DROP:
        return ""
    special = _SPECIAL.get(ord(ch), ch)
    if special is None:
        return ""
    if special != ch:
        return special
    decomposed = unicodedata.normalize("NFKD", ch)
    base = "".join(c for c in decomposed if not unicodedata.combining(c))
    return base.casefold()


@lru_cache(maxsize=1)
def _combining_marks() -> re.Pattern[str]:
    """Every combining mark as one character class (much faster than testing each character)."""
    ranges: list[list[int]] = []
    for code in range(0x300, sys.maxunicode + 1):
        if unicodedata.combining(chr(code)):
            if ranges and ranges[-1][1] == code - 1:
                ranges[-1][1] = code
            else:
                ranges.append([code, code])
    return re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in ranges) + "]+")


def fold(text: str) -> str:
    """Lower-case text without diacritics or apostrophes (for matching only)."""
    text = _DROP_PATTERN.sub("", text or "")
    if not text.isascii():
        text = text.replace("ı", "i").replace("ß", "ss")
        text = _combining_marks().sub("", unicodedata.normalize("NFKD", text))
    return text.casefold()


def query_words(query: str) -> list[str]:
    words = [w for w in re.split(r"\s+", fold(query).strip()) if w]
    # Longest words first: they are the most selective.
    unique = sorted(set(words), key=len, reverse=True)
    return unique[:MAX_QUERY_WORDS]


def _folded_with_map(text: str) -> tuple[str, list[int]]:
    """Folded text plus, for each folded character, the index of its source character."""
    out: list[str] = []
    index: list[int] = []
    for i, ch in enumerate(text):
        folded = _fold_char(ch)
        out.append(folded)
        index.extend([i] * len(folded))
    return "".join(out), index


def _source_index(text: str, position: int) -> int:
    """Index of the character in `text` that the folded character at `position` came from."""
    # The folded text of a longer beginning is never shorter. Growing steps first, so that a
    # match near the start of a long text does not fold all of it again.
    low, high = 0, min(256, len(text))
    while high < len(text) and len(fold(text[:high])) <= position:
        low, high = high, min(high * 4, len(text))
    while low < high:
        middle = (low + high) // 2
        if len(fold(text[: middle + 1])) > position:
            high = middle
        else:
            low = middle + 1
    return low


def make_snippet(text: str, words: list[str], folded: str | None = None) -> dict | None:
    """A passage around the first match, with the character ranges of every match in it.

    Only the first match is looked up: a long note can hold a word a million times, and
    listing every place for a 180-character passage kept the server busy.
    """
    folded = fold(text) if folded is None else folded
    found = [(position, len(word)) for word in words if (position := folded.find(word)) >= 0]
    if not found:
        return None
    position, length = min(found)
    first = _source_index(text, position)
    first_end = _source_index(text, position + length - 1) + 1
    begin = max(0, first - SNIPPET_CHARS // 3)
    end = min(len(text), begin + SNIPPET_CHARS)
    # Start and end on word boundaries.
    if begin > 0:
        space = text.find(" ", begin, first)
        begin = space + 1 if space >= 0 else begin
    if end < len(text):
        space = text.rfind(" ", first_end, end)
        end = space if space > 0 else end
    piece = re.sub(r"\s+", " ", text[begin:end])
    display = ("…" if begin > 0 else "") + piece + ("…" if end < len(text) else "")
    return {"text": display, "ranges": _ranges(display, words)}


def _ranges(display: str, words: list[str]) -> list[list[int]]:
    """Character ranges of the query words in the shown passage (for highlighting)."""
    folded, index = _folded_with_map(display)
    ranges = []
    for word in words:
        start = 0
        while (pos := folded.find(word, start)) >= 0:
            end = index[pos + len(word) - 1] + 1
            # Keep trailing vowel marks / accents with the highlighted word.
            while end < len(display) and unicodedata.combining(display[end]):
                end += 1
            ranges.append([index[pos], end])
            start = pos + len(word)
    return sorted(ranges)


# ── sources ─────────────────────────────────────────────────────────────────

@dataclass
class _FileIndex:
    stamp: str
    paged: bool
    blocks: list[tuple[str, str, int]] = field(default_factory=list)  # (content, folded, page)
    size: int = 0  # approximate bytes held (original + folded text)


def _cache_budget() -> int:
    try:
        return max(1, int(os.getenv("PROJECT_SEARCH_CACHE_MB", "128"))) * 1024 * 1024
    except ValueError:
        return 128 * 1024 * 1024


# Least recently used first. Bounded by PROJECT_SEARCH_CACHE_MB: without a bound
# every searched source stayed in memory for the life of the process, including
# sources that had since been deleted.
_file_cache: "OrderedDict[str, _FileIndex]" = OrderedDict()
_cache_bytes = 0


def _cache_put(file_id: str, entry: _FileIndex) -> None:
    global _cache_bytes
    forget_file(file_id)
    budget = _cache_budget()
    if entry.size > budget:
        return  # larger than the whole cache: rebuilt on each search instead
    _file_cache[file_id] = entry
    _cache_bytes += entry.size
    while _cache_bytes > budget and _file_cache:
        _, oldest = _file_cache.popitem(last=False)
        _cache_bytes -= oldest.size


def forget_file(file_id: str) -> None:
    """Drop a source from the search cache (it changed or was deleted)."""
    global _cache_bytes
    old = _file_cache.pop(file_id, None)
    if old is not None:
        _cache_bytes -= old.size


async def _file_index(db: AsyncSession, file_id: str, stamp: str, file_type: str | None) -> _FileIndex:
    from models.block import Block

    cached = _file_cache.get(file_id)
    if cached is not None and cached.stamp == stamp:
        _file_cache.move_to_end(file_id)
        return cached
    rows = (
        await db.execute(
            select(Block.content, Block.page).where(Block.file_id == file_id).order_by(Block.block_index.asc())
        )
    ).all()
    pages = {page for _, page in rows if page}
    blocks = await asyncio.to_thread(
        lambda: [(content or "", fold(content or ""), page or 0) for content, page in rows]
    )
    entry = _FileIndex(
        stamp=stamp,
        paged=file_type == "pdf" or len(pages) > 1,
        blocks=blocks,
        # str stores 1-4 bytes per character; 2 is a fair middle for mixed scripts.
        size=sum(2 * (len(content) + len(folded)) + 64 for content, folded, _ in blocks),
    )
    _cache_put(file_id, entry)
    return entry


# Matching runs in worker threads, a few searches at a time, so that a search over very
# large notes or sources delays other searches at most, never the rest of the app.
SEARCHES_AT_ONCE = 3


def _match_file(index: _FileIndex, words: list[str]) -> tuple[int, list[dict]]:
    count = 0
    snippets: list[dict] = []
    for content, folded, page in index.blocks:
        if all(w in folded for w in words):
            count += 1
            if len(snippets) < MAX_SNIPPETS:
                snippet = make_snippet(content, words, folded)
                if snippet:
                    if index.paged and page:
                        snippet["page"] = page
                    snippets.append(snippet)
    return count, snippets


async def search_files(db: AsyncSession, project_id: str, query: str) -> list[dict]:
    from models.file import File

    words = query_words(query)
    if not words:
        return []
    files = (
        await db.execute(
            select(File.id, File.file_name, File.file_type, File.updated_at).where(
                File.project_id == project_id, File.status == "ready"
            )
        )
    ).all()
    results = []
    for file_id, file_name, file_type, updated_at in files:
        async with loop_slots("project-search", SEARCHES_AT_ONCE):
            index = await _file_index(db, file_id, str(updated_at), file_type)
            count, snippets = await asyncio.to_thread(_match_file, index, words)
        name_match = all(w in fold(file_name) for w in words)
        if count or name_match:
            results.append({
                "id": file_id,
                "name_match": name_match,
                "count": count,
                "snippets": snippets,
            })
    results.sort(key=lambda r: (not r["name_match"], -r["count"]))
    return results


# ── notes and results ───────────────────────────────────────────────────────

# Emphasis and code marks and heading hashes are not part of the text the reader sees.
_MARKDOWN_MARKS = re.compile(r"\*\*|__|~~|`|^#{1,6}\s+", re.MULTILINE)


def _feature_text(blocks: list) -> list[str]:
    """Readable text of a result's blocks (citation markers left out)."""
    texts: list[str] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if node.get("type") == "citation_ref" or node.get("block_type") in ("audio", "image"):
                return
            for key, value in node.items():
                if key in ("content", "text", "question", "answer", "front", "back", "label") and isinstance(value, str):
                    if value.strip():
                        texts.append(_MARKDOWN_MARKS.sub("", value))
                elif isinstance(value, (list, dict)):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(blocks)
    return texts


async def search_features(db: AsyncSession, project_id: str, query: str) -> dict[str, list[dict]]:
    """Matches in notes/quick results ("features") and in report sections, grouped by report ("workflows")."""
    from models.feature import Feature
    from models.workflow import Workflow

    words = query_words(query)
    if not words:
        return {"features": [], "workflows": []}
    rows = (
        await db.execute(
            select(Feature.id, Feature.workflow_id, Feature.title, Feature.step_name, Feature.blocks_json).where(
                Feature.project_id == project_id,
                Feature.status == "completed",
            )
        )
    ).all()
    titles = dict(
        (await db.execute(select(Workflow.id, Workflow.title).where(Workflow.project_id == project_id))).all()
    )
    async with loop_slots("project-search", SEARCHES_AT_ONCE):
        return await asyncio.to_thread(_match_features, rows, titles, words)


def _match_features(rows, titles: dict[str, str], words: list[str]) -> dict[str, list[dict]]:
    features: list[dict] = []
    reports: dict[str, dict] = {}
    for feature_id, workflow_id, title, step_name, blocks_json in rows:
        try:
            blocks = json.loads(blocks_json) if blocks_json else []
        except ValueError:
            blocks = []
        name = title or step_name or ""
        count = 0
        snippets: list[dict] = []
        for text in _feature_text(blocks):
            folded = fold(text)
            if all(w in folded for w in words):
                count += 1
                if len(snippets) < MAX_SNIPPETS:
                    snippet = make_snippet(text, words, folded)
                    if snippet:
                        snippets.append(snippet)
        if workflow_id:
            entry = reports.setdefault(
                workflow_id,
                {
                    "id": workflow_id,
                    "name_match": all(w in fold(titles.get(workflow_id) or "") for w in words),
                    "count": 0,
                    "snippets": [],
                },
            )
            entry["count"] += count
            for snippet in snippets:
                if len(entry["snippets"]) < MAX_SNIPPETS:
                    entry["snippets"].append(snippet | {"section": name})
            continue
        name_match = all(w in fold(name) for w in words)
        if count or name_match:
            features.append({"id": feature_id, "name_match": name_match, "count": count, "snippets": snippets})
    workflows = [r for r in reports.values() if r["count"] or r["name_match"]]
    features.sort(key=lambda r: (not r["name_match"], -r["count"]))
    workflows.sort(key=lambda r: (not r["name_match"], -r["count"]))
    return {"features": features, "workflows": workflows}
