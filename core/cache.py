from __future__ import annotations
import hashlib
import json
from pathlib import Path
from typing import Optional

import diskcache
from diskcache.core import MODE_BINARY, MODE_RAW

from config import cfg


class JSONDisk(diskcache.Disk):
    """Stores cached values as JSON. diskcache's default pickles them, and loading a pickle runs code."""

    def store(self, value, read, key=diskcache.UNKNOWN):
        if not read:
            value = json.dumps(value).encode("utf-8")
        return super().store(value, read, key=key)

    def fetch(self, mode, filename, value, read):
        # Checked before super().fetch, which would unpickle a MODE_PICKLE row.
        if not read and mode not in (MODE_RAW, MODE_BINARY):  # bytes are RAW in the db, BINARY in a file
            raise ValueError("Cache entry is not JSON.")
        data = super().fetch(mode, filename, value, read)
        return data if read else json.loads(data.decode("utf-8"))


class QueryCache:
    def __init__(self, cache_dir: Path = cfg.cache_dir, ttl: int = cfg.cache_ttl):
        # A subfolder, so entries written by the old pickle-based cache are never opened.
        cache_dir = Path(cache_dir) / "json"
        cache_dir.mkdir(parents=True, exist_ok=True)
        self._cache = diskcache.Cache(str(cache_dir), disk=JSONDisk)
        self._ttl = ttl

    def _make_key(self, query: str, context: str = "") -> str:
        raw = json.dumps({"q": query.strip().lower(), "ctx": context}, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()

    def get(self, query: str, context: str = "") -> Optional[str]:
        try:
            return self._cache.get(self._make_key(query, context))
        except Exception:
            return None  # an entry that isn't valid JSON counts as a miss

    def set(self, query: str, answer: str, context: str = "") -> None:
        self._cache.set(self._make_key(query, context), answer, expire=self._ttl)

    def clear(self) -> None:
        self._cache.clear()

    def stats(self) -> dict:
        return {"size": len(self._cache), "volume_bytes": self._cache.volume()}
