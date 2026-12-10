"""Indexing must work when only the data folders are writable (as under the systemd unit).

The service user cannot write to the application directory, only to .index/, .cache/, .kb/ and files/.
Run: .venv/bin/python -m unittest tests.test_indexing -v
Uses a fake embedding model, so Gemini is never called.
"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("GEMINI_API_KEY", "fake-key")

import numpy as np

from config import cfg
from core.bm25_store import BM25Store
from core.cache import QueryCache
from core.vector_store import FAISSVectorStore
from server import kb as K


class FakeEmbeddings:
    def embed(self, texts, batch_size=32, model=None):
        rng = np.random.default_rng(len(texts))
        v = rng.random((len(texts), 8), dtype=np.float32) + 0.1
        return v / np.linalg.norm(v, axis=1, keepdims=True)


class Indexing(unittest.TestCase):
    def test_build_needs_no_write_access_outside_the_index_folder(self):
        root = Path(tempfile.mkdtemp())
        app = root / "app"
        (app / "index").mkdir(parents=True)
        doc = root / "note.txt"
        doc.write_text("Machine learning is a field of study. " * 40)

        old = (K.INDEX_DIR, K.get_embedding_model, cfg.embedding_model)
        K.INDEX_DIR = app / "index"
        K.get_embedding_model = lambda: FakeEmbeddings()
        os.chmod(app, 0o555)  # like /opt/kb: the service user cannot create anything next to the index folder
        try:
            kb = object.__new__(K.KnowledgeBase)
            kb.lock = threading.RLock()
            kb.vs, kb.bm, kb._pages_cache = FAISSVectorStore(dim=8), BM25Store(), {}
            kb.cache = QueryCache(root / "cache", ttl=60)
            kb.manifest = {"documents": {}}
            job = {"warnings": [], "state": "running", "stage": 0, "detail": ""}
            manifest = {"documents": {}}
            kb._build(job, manifest, [("note.txt", doc)], [], "gemini-embedding-001", 128, 16)
        finally:
            os.chmod(app, 0o755)
            K.INDEX_DIR, K.get_embedding_model, cfg.embedding_model = old

        self.assertEqual(job["state"], "done", job)
        self.assertGreater(kb.vs.total_chunks, 0)
        self.assertEqual(sorted(p.name for p in (app / "index").iterdir()),
                         ["bm25.json", "faiss.index", "manifest.json", "metadata.json"])


if __name__ == "__main__":
    unittest.main()
