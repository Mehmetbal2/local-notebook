"""Keyword search next to vector search: names and terms are found, results stay current."""

import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent.tools.query_knowledge_base import CitationState, QueryKBParams, QueryKnowledgeBaseTool
from services import embedding_service, keyword_search, vector_service
from utils.errors import UserFacingError

SCHEMA = """
CREATE TABLE files (id TEXT PRIMARY KEY, project_id TEXT, file_name TEXT, file_type TEXT, status TEXT, updated_at TEXT);
CREATE TABLE segments (id TEXT PRIMARY KEY, file_id TEXT, project_id TEXT, segment_index INTEGER,
                       content TEXT, summary TEXT, block_ids TEXT, created_at TEXT);
CREATE TABLE blocks (block_id TEXT, file_id TEXT, extra TEXT);
"""


class Library(unittest.TestCase):
    """A small main database in a temporary data directory."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.db_path = self.data / "main.db"
        for patcher in (
            mock.patch.object(keyword_search, "get_data_dir", return_value=self.data),
            mock.patch.object(keyword_search, "get_sqlite_db_path", return_value=str(self.db_path)),
            mock.patch("paths.get_sqlite_db_path", return_value=str(self.db_path)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.db = sqlite3.connect(self.db_path)
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)

    def add_file(self, file_id, passages, project="p1", name=None, status="ready", stamp="2026-01-01", kind="txt"):
        self.db.execute("DELETE FROM segments WHERE file_id = ?", (file_id,))
        self.db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?)",
                        (file_id, project, name or f"{file_id}.txt", kind, status, stamp))
        self.db.executemany(
            "INSERT INTO segments VALUES (?,?,?,?,?,?,?,?)",
            [(f"{file_id}_s_{i}", file_id, project, i, text, f"özet {i}", None, stamp) for i, text in enumerate(passages)],
        )
        self.db.commit()


class KeywordSearch(Library):
    def test_names_match_without_diacritics_apostrophes_and_endings(self):
        self.add_file("a", [
            "Halifenin görevleri üzerine genel bir bölüm.",
            "Ebû Ya‘lâ el-Ferrâ’nın Mâverdî’den farkı tefvîz vezirliğinde görülür.",
            "Vergi ve haraç üzerine bir bölüm.",
        ])
        for query in ("ebu yala", "EBÛ YA'LÂ", "Maverdinin görüşü", "tefviz veziri nedir?"):
            with self.subTest(query):
                self.assertEqual(keyword_search.search("p1", query)[:1], ["a_s_1"])

    def test_arabic_matches_with_and_without_vowels_and_article(self):
        self.add_file("a", ["بَابُ الْأَحْكَامِ السُّلْطَانِيَّةِ", "كتاب الصلاة", "في الخراج"])
        self.assertEqual(keyword_search.search("p1", "احكام سلطانية"), ["a_s_0"])
        self.assertEqual(keyword_search.search("p1", "صلاة"), ["a_s_1"])

    def test_numbers_are_exact(self):
        self.add_file("a", ["Madde 24 hükmü", "Madde 245 hükmü"])
        self.assertEqual(keyword_search.search("p1", "madde 24")[0], "a_s_0")

    def test_questions_without_content_words_find_nothing(self):
        self.add_file("a", ["bu bir metin", "nedir ve nasıl"])
        self.assertEqual(keyword_search.search("p1", "Bu nedir, nasıl?"), [])
        self.assertEqual(keyword_search.search("p1", "  "), [])

    def test_one_shared_common_word_is_not_enough(self):
        self.add_file("a", ["Şehir planlaması ve altyapı"])
        self.assertEqual(keyword_search.search("p1", "Fârâbî erdemli şehir mutluluk öğretisi siyaset"), [])

    def test_only_the_selected_ready_sources_of_the_project_are_searched(self):
        self.add_file("a", ["imamet bahsi"])
        self.add_file("b", ["imamet bahsi"])
        self.add_file("c", ["imamet bahsi"], project="p2")
        self.add_file("d", ["imamet bahsi"], status="processing")
        self.assertEqual(sorted(keyword_search.search("p1", "imamet")), ["a_s_0", "b_s_0"])
        self.assertEqual(keyword_search.search("p1", "imamet", ["b", "c"]), ["b_s_0"])

    def test_changed_and_deleted_sources_are_followed(self):
        self.add_file("a", ["imamet bahsi"])
        self.assertEqual(keyword_search.search("p1", "imamet"), ["a_s_0"])
        self.add_file("a", ["vezaret bahsi"], stamp="2026-01-02")
        self.assertEqual(keyword_search.search("p1", "imamet"), [])
        self.assertEqual(keyword_search.search("p1", "vezaret"), ["a_s_0"])
        self.db.execute("DELETE FROM files")
        self.db.commit()
        self.assertEqual(keyword_search.search("p1", "vezaret"), [])
        keyword_search.prune()
        with sqlite3.connect(self.data / keyword_search.INDEX_FILE) as index:
            self.assertEqual(index.execute("SELECT COUNT(*) FROM passages").fetchone()[0], 0)
            self.assertEqual(index.execute("SELECT COUNT(*) FROM words WHERE words MATCH 'vezaret'").fetchone()[0], 0)

    def test_sources_of_older_versions_are_listed_for_indexing(self):
        self.add_file("a", ["imamet"])
        self.add_file("b", ["vezaret"])
        self.assertEqual(sorted(keyword_search.missing_files()), [("p1", "a"), ("p1", "b")])
        keyword_search.index_file("p1", "a")
        self.assertEqual(keyword_search.missing_files(), [("p1", "b")])

    def test_a_damaged_index_file_is_built_again(self):
        self.add_file("a", ["imamet bahsi"])
        (self.data / keyword_search.INDEX_FILE).write_bytes(os.urandom(5000))
        self.assertEqual(keyword_search.search("p1", "imamet"), ["a_s_0"])

    def test_query_syntax_is_only_text(self):
        self.add_file("a", ["imamet bahsi"])
        self.assertEqual(keyword_search.search("p1", 'imamet" OR body:* NEAR('), ["a_s_0"])

    def test_fusion_prefers_what_both_searches_found(self):
        self.assertEqual(keyword_search.fuse(["a", "b", "c"], ["c", "d"], 3), ["c", "a", "b"])
        self.assertEqual(keyword_search.fuse([], ["x", "y"], 1), ["x"])


class QueryTool(Library, unittest.IsolatedAsyncioTestCase):
    async def run_tool(self, vector_hits, query="Ebu Yala", embedding=None, **params):
        state = CitationState()
        state.project_id = "p1"

        async def embed(_text):
            if embedding:
                raise embedding
            return [0.0]

        with mock.patch.object(embedding_service, "embed_single", embed), \
                mock.patch.object(vector_service, "search", return_value=vector_hits), \
                mock.patch.object(vector_service, "search_images", return_value=[]):
            result = await QueryKnowledgeBaseTool(state)(QueryKBParams(query=query, **params))
        return result, state

    @staticmethod
    def hit(segment_id, name="eski.txt"):
        return {"segment_id": segment_id, "file_id": segment_id.split("_")[0], "file_name": name,
                "segment_index": 0, "content": "eski metin", "summary": "eski özet", "score": 0.1}

    async def test_a_name_missed_by_vectors_is_found_and_cited(self):
        self.add_file("a", ["genel bölüm", "Ebû Ya‘lâ bu görüştedir"])
        result, state = await self.run_tool([self.hit("a_s_0")])
        self.assertEqual({m["segment_id"] for m in state.citations_map.values()}, {"a_s_0", "a_s_1"})
        self.assertEqual(json.loads(result.output)[0]["count"], 2)

    async def test_renamed_and_deleted_sources(self):
        self.add_file("a", ["genel bölüm"], name="yeni ad.txt")
        _, state = await self.run_tool([self.hit("a_s_0"), self.hit("silinen_s_0")])
        self.assertEqual([m["file_name"] for m in state.citations_map.values()], ["yeni ad.txt"])

    async def test_keyword_matches_are_kept_when_embedding_is_down(self):
        self.add_file("a", ["Ebû Ya‘lâ bu görüştedir"])
        down = UserFacingError("Gömme servisi yanıt vermiyor")
        result, _ = await self.run_tool([], embedding=down)
        self.assertFalse(result.is_error)
        self.assertIn("Gömme servisi yanıt vermiyor", result.output)
        result, _ = await self.run_tool([], query="bulunmayan kelime", embedding=down)
        self.assertTrue(result.is_error)

    async def test_result_count_is_limited(self):
        self.assertEqual(QueryKBParams(query="x", num=500).num, 20)
        self.assertEqual(QueryKBParams(query="x", num=0).num, 1)

    async def test_audio_passages_carry_their_time(self):
        self.add_file("a", ["konuşma metni"], kind="mp3")
        self.db.execute("UPDATE segments SET block_ids = '[\"b1\"]'")
        self.db.execute("INSERT INTO blocks VALUES ('b1', 'a', ?)", (json.dumps({"time_start": 61000, "time_end": 125000, "speaker": 0}),))
        self.db.commit()
        _, state = await self.run_tool([self.hit("a_s_0")], query="x")
        self.assertEqual(state.citations_map["citation_0"]["time_range"], "01:01-02:05")


class NotLoadedCollection(unittest.TestCase):
    def test_a_collection_that_is_still_loading_is_asked_again(self):
        client = mock.Mock()
        client.has_collection.return_value = True
        calls = mock.Mock(side_effect=[RuntimeError("Collection 'x' is in state 'loading'; call load()"), ["hit"]])
        with mock.patch.object(vector_service.time, "sleep"):
            self.assertEqual(vector_service._with_loaded(client, "x", calls), ["hit"])
        client.load_collection.assert_called_once()
        with self.assertRaises(ValueError):
            vector_service._with_loaded(client, "x", mock.Mock(side_effect=ValueError("bad filter")))


if __name__ == "__main__":
    unittest.main()
