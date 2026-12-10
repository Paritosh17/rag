from __future__ import annotations
from pathlib import Path
from typing import List, Dict, Any

from rank_bm25 import BM25Okapi

from config import cfg
from core.document_processor import Chunk
from core.safe_io import load_metadata, read_json, write_json


def _tokenize(text: str) -> List[str]:
    return text.lower().split()


class BM25Store:
    def __init__(self):
        self._bm25: BM25Okapi | None = None
        self._metadata: List[Dict[str, Any]] = []

    def add_chunks(self, chunks: List[Chunk]) -> None:
        self.set_entries([{**c.metadata, "chunk_id": c.chunk_id, "text": c.text} for c in chunks])

    def set_entries(self, entries: List[Dict[str, Any]]) -> None:
        """Index entries that already carry their chunk_id and text (so ids match the vector store)."""
        self._bm25 = BM25Okapi([_tokenize(e["text"]) for e in entries]) if entries else None
        self._metadata = list(entries)

    def search(self, query: str, top_k: int = cfg.top_k_sparse) -> List[Dict[str, Any]]:
        if self._bm25 is None:
            return []
        tokens = _tokenize(query)
        scores = self._bm25.get_scores(tokens)
        top_indices = scores.argsort()[::-1][:top_k]
        results = []
        for rank, idx in enumerate(top_indices, start=1):
            entry = dict(self._metadata[idx])
            entry["bm25_score"] = float(scores[idx])
            entry["rank_sparse"] = rank
            results.append(entry)
        return results

    def save(self, directory: Path | str) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        # The BM25 statistics are rebuilt from the text on load, so only the entries are stored.
        write_json(directory / "bm25.json", {"metadata": self._metadata})

    def load(self, directory: Path | str) -> None:
        directory = Path(directory)
        if (directory / "bm25.json").exists():
            entries = read_json(directory / "bm25.json")["metadata"]
        else:
            # Index from an older version: it held the same entries as the vector store.
            entries = load_metadata(directory)["metadata"]
        self.set_entries(entries)
