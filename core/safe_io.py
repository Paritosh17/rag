"""Index metadata on disk: JSON, plus a read-only path for indexes written by older versions.

Older versions saved metadata with pickle, which runs code when loaded. Legacy files are still
read, but through an unpickler that refuses every global, so only plain data (dict, list, str,
int, float, bool, None) can come out of them.
"""
from __future__ import annotations

import io
import json
import pickle
from pathlib import Path
from typing import Any, Dict


class _PlainDataUnpickler(pickle.Unpickler):
    def find_class(self, module: str, name: str):
        raise pickle.UnpicklingError(f"Refusing to load {module}.{name} from a legacy index file.")


def read_legacy_pickle(path: Path) -> Any:
    return _PlainDataUnpickler(io.BytesIO(path.read_bytes())).load()


def write_json(path: Path, data: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_metadata(directory: Path) -> Dict[str, Any]:
    """{'metadata': [...], 'texts': [...]} from metadata.json, or from a legacy metadata.pkl."""
    directory = Path(directory)
    if (directory / "metadata.json").exists():
        return read_json(directory / "metadata.json")
    return read_legacy_pickle(directory / "metadata.pkl")


LEGACY_FILES = ("metadata.pkl", "bm25.pkl")


def has_legacy_files(directory: Path) -> bool:
    return any((Path(directory) / f).exists() for f in LEGACY_FILES)


def remove_legacy_files(directory: Path) -> None:
    for f in LEGACY_FILES:
        (Path(directory) / f).unlink(missing_ok=True)
