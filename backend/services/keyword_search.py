"""Word search over the text passages of sources, next to the meaning-based (vector) search.

Vector search finds passages about a topic, but often misses an exact name, term or
number ("Ebû Ya'lâ", "tefvîz", "Madde 24"). Those are found here by their words,
ignoring case, diacritics, apostrophes and the Arabic article, and ranked with BM25.

The index is an SQLite FTS5 file of its own in the data directory. It holds nothing that is not
in the main database: it is filled when a source is first searched (or right after it was
processed), can be deleted at any time and is left out of backups.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from collections.abc import Iterable, Sequence
from contextlib import closing
from pathlib import Path

from paths import get_data_dir, get_sqlite_db_path
from services.project_search import fold

logger = logging.getLogger("service.keyword_search")

INDEX_FILE = "keyword_index.db"
# Raise when `index_words` changes, so existing indexes are built again.
INDEX_VERSION = 1
MAX_QUERY_WORDS = 16
_BATCH = 400

_WORD = re.compile(r"\w+")
_ARABIC = re.compile(r"[\u0600-\u06ff]")
_ARABIC_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه"})
_ARABIC_ARTICLE = re.compile(r"^(?:و|ف|ب|ك)?ال(?=\w{3})|^لل(?=\w{3})")

# Question words and particles that say nothing about the passage looked for (folded forms).
STOP_WORDS = frozenset(
    """
    acaba ama ancak bir biri bu bunu bunun bunlar cok da daha de degil diye en gibi hakkinda hangi hangisi hem
    her icin ile ilgili ise kac kadar ki kim kimdir mi mu nasil ne neden nedir nelerdir nerede nicin niye
    olan olarak olur onun sadece su ve veya ya yani var midir mudur soyle acikla anlat ozetle
    a about an and are as at be by can did do does explain for from had has have how in is it its of on or
    summarize tell that the their there these they this to was were what when where which who whose why will with
    ما من في على عن الى هل كيف لماذا متى اين هو هي هذا هذه ذلك التي الذي و او ثم قد لا ان
    """.split()
)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


# ── words ───────────────────────────────────────────────────────────────────

def index_words(text: str) -> list[str]:
    """The searchable words of a text: folded, Arabic letters unified, without the article."""
    words = []
    for word in _WORD.findall(fold(text)):
        if _ARABIC.search(word):
            word = _ARABIC_ARTICLE.sub("", word.translate(_ARABIC_LETTERS))
        words.append(word)
    return words


def query_terms(query: str) -> list[str]:
    seen: dict[str, None] = {}
    for word in index_words(query):
        if (len(word) >= 2 or word.isdigit()) and word not in STOP_WORDS:
            seen.setdefault(word)
    return list(seen)[:MAX_QUERY_WORDS]


def _stem(word: str) -> str:
    """The part of a word that survives the usual endings ("imametin" and "imameti" share "imame").

    Turkish and Arabic words carry their endings with them; without a dictionary, the
    beginning of a longer word is a workable common form.
    """
    if word.isdigit() or len(word) <= 4:
        return word
    return word[: max(4, round(len(word) * 0.65))]


def _match_expression(terms: Sequence[str]) -> str:
    parts = []
    for term in terms:
        if term.isdigit():
            parts.append(f'"{term}"')
            continue
        # The whole word counts on top of its beginning, so exact matches rank first.
        parts.append(f'"{term}"*')
        stem = _stem(term)
        if stem != term:
            parts.append(f'"{stem}"*')
    return " OR ".join(parts)


def _coverage(terms: Sequence[str], words: Iterable[str]) -> float:
    """Which share of the question's words a passage contains, by weight of their length."""
    words = set(words)
    total = found = 0.0
    for term in terms:
        weight = min(len(term), 10)
        total += weight
        if term in words or (not term.isdigit() and any(word.startswith(_stem(term)) for word in words)):
            found += weight
    return found / total if total else 0.0


# ── index file ──────────────────────────────────────────────────────────────

def index_path() -> Path:
    return get_data_dir() / INDEX_FILE


def _lock_for(path: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(str(path), threading.Lock())


def _open_index(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=30)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        if connection.execute("PRAGMA user_version").fetchone()[0] != INDEX_VERSION:
            # "contentless": the words are indexed, the text itself is not stored again.
            supports_delete = sqlite3.sqlite_version_info >= (3, 43)
            options = ", content='', contentless_delete=1" if supports_delete else ""
            connection.executescript(
                f"""
                BEGIN;
                DROP TABLE IF EXISTS words;
                DROP TABLE IF EXISTS passages;
                DROP TABLE IF EXISTS sources;
                CREATE VIRTUAL TABLE words USING fts5(body, tokenize="unicode61 remove_diacritics 0"{options});
                CREATE TABLE passages (rowid INTEGER PRIMARY KEY, segment_id TEXT NOT NULL, file_id TEXT NOT NULL);
                CREATE INDEX passages_file ON passages (file_id);
                CREATE TABLE sources (file_id TEXT PRIMARY KEY, stamp TEXT NOT NULL);
                PRAGMA user_version = {INDEX_VERSION};
                COMMIT;
                """
            )
        return connection
    except BaseException:
        connection.close()
        raise


def _open_main() -> sqlite3.Connection:
    connection = sqlite3.connect(get_sqlite_db_path(), timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def _marks(values: Sequence) -> str:
    return ",".join("?" * len(values))


def _stamps(main: sqlite3.Connection, project_id: str, file_ids: Sequence[str] | None) -> dict[str, str]:
    """file id -> what identifies its current passages; only sources that can be searched."""
    query = """
        SELECT f.id AS id, COUNT(s.id) AS passages, MAX(s.created_at) AS newest
        FROM files f JOIN segments s ON s.file_id = f.id
        WHERE f.project_id = ? AND f.status = 'ready'
    """
    values: list = [project_id]
    if file_ids is not None:
        query += f" AND f.id IN ({_marks(file_ids)})"
        values += file_ids
    return {
        row["id"]: f"{row['passages']}:{row['newest']}"
        for row in main.execute(query + " GROUP BY f.id", values)
    }


def _remove(index: sqlite3.Connection, file_id: str) -> None:
    index.execute("DELETE FROM words WHERE rowid IN (SELECT rowid FROM passages WHERE file_id = ?)", (file_id,))
    index.execute("DELETE FROM passages WHERE file_id = ?", (file_id,))
    index.execute("DELETE FROM sources WHERE file_id = ?", (file_id,))


def _add(index: sqlite3.Connection, main: sqlite3.Connection, file_id: str, stamp: str) -> None:
    rows = main.execute(
        "SELECT id, content, summary FROM segments WHERE file_id = ? ORDER BY segment_index", (file_id,)
    )
    while batch := rows.fetchmany(_BATCH):
        for row in batch:
            cursor = index.execute(
                "INSERT INTO passages (segment_id, file_id) VALUES (?, ?)", (row["id"], file_id)
            )
            index.execute(
                "INSERT INTO words (rowid, body) VALUES (?, ?)",
                (cursor.lastrowid, " ".join(index_words(row["content"] or ""))),
            )
    index.execute("INSERT INTO sources (file_id, stamp) VALUES (?, ?)", (file_id, stamp))


def _update(index: sqlite3.Connection, main: sqlite3.Connection, project_id: str, file_ids) -> list[str]:
    """Bring the index up to date for the given sources; returns the searchable ones."""
    stamps = _stamps(main, project_id, file_ids)
    known = dict(index.execute(
        f"SELECT file_id, stamp FROM sources WHERE file_id IN ({_marks(list(stamps))})", list(stamps)
    )) if stamps else {}
    for file_id, stamp in stamps.items():
        if known.get(file_id) != stamp:
            with index:  # one transaction per source
                _remove(index, file_id)
                _add(index, main, file_id, stamp)
    return list(stamps)


def _discard_index(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def _with_index(work):
    """Run `work(index, main)`; a damaged index file is deleted and built again once."""
    path = index_path()
    with _lock_for(path):
        for attempt in range(2):
            try:
                with closing(_open_index(path)) as index, closing(_open_main()) as main:
                    return work(index, main)
            except sqlite3.DatabaseError as exc:
                if attempt or isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc):
                    raise
                logger.warning("The keyword index is unusable (%s); building it again", exc)
                _discard_index(path)


# ── public ──────────────────────────────────────────────────────────────────

def index_file(project_id: str, file_id: str) -> None:
    """Index a source right after processing, so its first question is not slower."""
    _with_index(lambda index, main: _update(index, main, project_id, [file_id]))


def missing_files() -> list[tuple[str, str]]:
    """(project id, file id) of the ready sources that are not in the index yet."""

    def work(index, main):
        known = {row[0] for row in index.execute("SELECT file_id FROM sources")}
        rows = main.execute("SELECT id, project_id FROM files WHERE status = 'ready' ORDER BY updated_at DESC")
        return [(row["project_id"], row["id"]) for row in rows if row["id"] not in known]

    return _with_index(work)


def forget_files(file_ids: Sequence[str]) -> None:
    """Remove deleted sources from the index."""
    if not file_ids or not index_path().exists():
        return

    def work(index, _main):
        with index:
            for file_id in file_ids:
                _remove(index, file_id)

    _with_index(work)


def prune() -> None:
    """Drop sources that no longer exist (deleted while the index was unavailable)."""
    if not index_path().exists():
        return

    def work(index, main):
        existing = {row["id"] for row in main.execute("SELECT id FROM files")}
        gone = [row[0] for row in index.execute("SELECT file_id FROM sources") if row[0] not in existing]
        with index:
            for file_id in gone:
                _remove(index, file_id)

    _with_index(work)


def search(project_id: str, query: str, file_ids: Sequence[str] | None = None, top_k: int = 20) -> list[str]:
    """Ids of the passages that share the question's words, best first."""
    terms = query_terms(query)
    if not terms:
        return []

    def work(index, main):
        searchable = _update(index, main, project_id, list(file_ids) if file_ids else None)
        if not searchable:
            return []
        rows = index.execute(
            f"""
            SELECT p.segment_id FROM words JOIN passages p ON p.rowid = words.rowid
            WHERE words MATCH ? AND p.file_id IN ({_marks(searchable)})
            ORDER BY bm25(words) LIMIT ?
            """,
            [_match_expression(terms), *searchable, top_k * 2],
        ).fetchall()
        ids = [row[0] for row in rows]
        if len(terms) == 1 or not ids:
            return ids[:top_k]
        # A long question always shares some word with some passage; that alone is no answer.
        texts = dict(main.execute(f"SELECT id, content FROM segments WHERE id IN ({_marks(ids)})", ids).fetchall())
        return [i for i in ids if _coverage(terms, index_words(texts.get(i, ""))) >= 0.4][:top_k]

    return _with_index(work)


def fuse(vector_ids: Sequence[str], keyword_ids: Sequence[str], limit: int) -> list[str]:
    """Merge two ranked lists (reciprocal rank fusion): being high in either is good, in both is best."""
    scores: dict[str, float] = {}
    for ranked, weight in ((vector_ids, 1.0), (keyword_ids, 0.9)):
        for rank, item in enumerate(ranked):
            scores[item] = scores.get(item, 0.0) + weight / (20 + rank)
    return sorted(scores, key=scores.__getitem__, reverse=True)[:limit]
