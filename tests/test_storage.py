"""Storage checks (H3, L3): no code runs when index or cache files are loaded.

Run: .venv/bin/python -m unittest tests.test_storage -v
Works in temp folders; the real .index/ and .cache/ are not touched.
"""
import json
import os
import pickle
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OMP_NUM_THREADS", "1")

import numpy as np

from core.bm25_store import BM25Store
from core.cache import QueryCache
from core.document_processor import Chunk
from core.safe_io import read_legacy_pickle
from core.vector_store import FAISSVectorStore

MARKER = Path(tempfile.gettempdir()) / "kb_pickle_pwned"


class Evil:
    def __reduce__(self):
        return (Path(MARKER).write_text, ("pwned",))


class Storage(unittest.TestCase):
    def setUp(self):
        MARKER.unlink(missing_ok=True)
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        MARKER.unlink(missing_ok=True)

    def test_malicious_legacy_metadata_does_not_run(self):
        (self.tmp / "metadata.pkl").write_bytes(pickle.dumps(Evil()))
        with self.assertRaises(pickle.UnpicklingError):
            read_legacy_pickle(self.tmp / "metadata.pkl")
        self.assertFalse(MARKER.exists())

    def test_malicious_legacy_files_rejected_by_stores(self):
        (self.tmp / "metadata.pkl").write_bytes(pickle.dumps(Evil()))
        (self.tmp / "bm25.pkl").write_bytes(pickle.dumps(Evil()))
        for store in (BM25Store(), ):
            with self.assertRaises(pickle.UnpicklingError):
                store.load(self.tmp)
        self.assertFalse(MARKER.exists())

    def test_plain_legacy_metadata_still_loads(self):
        meta = [{"source": "a.txt", "chunk_id": "x", "text": "alpha beta gamma", "page": None}]
        (self.tmp / "metadata.pkl").write_bytes(pickle.dumps({"metadata": meta, "texts": ["alpha beta gamma"]}))
        bm = BM25Store()
        bm.load(self.tmp)
        self.assertEqual(bm.search("alpha")[0]["chunk_id"], "x")

    def test_round_trip_is_json_with_no_pickles(self):
        chunks = [Chunk(text=f"word{i} " * 12, metadata={"source": "a.txt", "chunk_index": i}) for i in range(3)]
        vs = FAISSVectorStore(dim=4)
        vs.index.add(np.eye(4, dtype=np.float32)[:3])
        for c in chunks:
            vs.metadata.append({**c.metadata, "chunk_id": c.chunk_id, "text": c.text})
            vs.texts.append(c.text)
        bm = BM25Store()
        bm.add_chunks(chunks)
        vs.save(self.tmp)
        bm.save(self.tmp)
        self.assertEqual(sorted(p.suffix for p in self.tmp.iterdir()), [".index", ".json", ".json"])
        vs2, bm2 = FAISSVectorStore(dim=4), BM25Store()
        vs2.load(self.tmp)
        bm2.load(self.tmp)
        self.assertEqual(vs2.metadata, vs.metadata)
        self.assertEqual(bm2.search("word1")[0]["chunk_id"], chunks[1].chunk_id)

    def test_chunk_ids_differ_for_identical_text(self):
        a = Chunk(text="same text " * 5, metadata={"source": "a.txt", "chunk_index": 0})
        b = Chunk(text="same text " * 5, metadata={"source": "b.txt", "chunk_index": 0})
        c = Chunk(text="same text " * 5, metadata={"source": "a.txt", "chunk_index": 1})
        self.assertEqual(len({a.chunk_id, b.chunk_id, c.chunk_id}), 3)
        self.assertEqual(len(a.chunk_id), 16)

    def test_cache_round_trip_json(self):
        cache = QueryCache(Path(tempfile.mkdtemp()), ttl=60)
        value = {"v": "kb-ui-1", "exchange": {"answer": "hi [1]", "sources": [{"n": 1}]}}
        cache.set("q", value, "ctx")
        self.assertEqual(cache.get("q", "ctx"), value)
        self.assertIsNone(cache.get("other", "ctx"))

    def test_cache_ignores_planted_pickle_rows(self):
        root = Path(tempfile.mkdtemp())
        cache = QueryCache(root, ttl=60)
        cache.set("q", {"ok": 1}, "ctx")
        cache._cache.close()
        key = cache._make_key("q", "ctx")
        con = sqlite3.connect(root / "json" / "cache.db")
        # mode 4 = pickle, the way the default diskcache Disk stores values
        con.execute("UPDATE Cache SET mode = 4, value = ? WHERE key = ?", (pickle.dumps(Evil()), key))
        con.commit()
        con.close()
        cache2 = QueryCache(root, ttl=60)
        self.assertIsNone(cache2.get("q", "ctx"))
        self.assertFalse(MARKER.exists())

    def test_old_pickle_cache_folder_is_not_opened(self):
        root = Path(tempfile.mkdtemp())
        QueryCache(root, ttl=60)
        self.assertTrue((root / "json").is_dir())


if __name__ == "__main__":
    unittest.main()
