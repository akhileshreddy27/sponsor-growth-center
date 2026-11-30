"""Thin service layer: one cached Dataset per data version, shared by the UI
and the AI analyst, so a saved edit is visible to both on the next call."""
from __future__ import annotations

import threading
from datetime import date

from . import db
from .analytics import Dataset, Snapshot

_lock = threading.Lock()
_cache: dict[str, Dataset] = {}


def dataset(conn) -> Dataset:
    v = db.data_version(conn)
    key = f"{id(conn)}:{v}"
    with _lock:
        ds = _cache.get(key)
        if ds is None:
            _cache.clear()
            ds = Dataset.load(conn, v)
            _cache[key] = ds
    return ds


def snapshot(conn, as_of: date | str) -> Snapshot:
    return Snapshot(dataset(conn), as_of)
