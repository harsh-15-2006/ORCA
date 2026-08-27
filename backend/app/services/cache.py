"""TTL cache for external responses.

Two rules ORCA must not break:
  1. A cached value always carries the timestamp it was retrieved at, so the UI
     can never present stale data as current.
  2. Cache keys never contain secrets.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import CACHE_DIR


@dataclass
class CacheEntry:
    value: Any
    stored_at: float
    ttl_seconds: float

    @property
    def age_seconds(self) -> float:
        return time.time() - self.stored_at

    @property
    def is_expired(self) -> bool:
        return self.age_seconds > self.ttl_seconds


class TTLCache:
    """Thread-safe in-memory cache with an optional disk tier.

    The disk tier lets ORCA still answer (clearly labelled as cached, with its
    real timestamp) when an upstream source is down - the 'failure-first'
    requirement - without ever fabricating a value.
    """

    def __init__(self, disk_dir: Path | None = None, max_entries: int = 512) -> None:
        self._mem: dict[str, CacheEntry] = {}
        self._lock = threading.Lock()
        self._max_entries = max_entries
        self._disk_dir = disk_dir
        if self._disk_dir is not None:
            self._disk_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def make_key(namespace: str, **parts: Any) -> str:
        payload = json.dumps(parts, sort_keys=True, default=str)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
        return f"{namespace}:{digest}"

    def _disk_path(self, key: str) -> Path | None:
        if self._disk_dir is None:
            return None
        safe = key.replace(":", "_")
        return self._disk_dir / f"{safe}.json"

    def get(self, key: str, allow_stale: bool = False) -> tuple[Any, float] | None:
        """Return (value, age_seconds) or None.

        `allow_stale=True` is used only by the graceful-degradation path, and
        the caller is responsible for labelling the result as stale in the UI.
        """
        with self._lock:
            entry = self._mem.get(key)
        if entry is None:
            entry = self._load_disk(key)
        if entry is None:
            return None
        if entry.is_expired and not allow_stale:
            return None
        return entry.value, entry.age_seconds

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        entry = CacheEntry(value=value, stored_at=time.time(), ttl_seconds=ttl_seconds)
        with self._lock:
            if len(self._mem) >= self._max_entries:
                oldest = min(self._mem.items(), key=lambda kv: kv[1].stored_at)[0]
                self._mem.pop(oldest, None)
            self._mem[key] = entry
        self._write_disk(key, entry)

    def _write_disk(self, key: str, entry: CacheEntry) -> None:
        path = self._disk_path(key)
        if path is None:
            return
        try:
            payload = {
                "value": entry.value,
                "stored_at": entry.stored_at,
                "ttl_seconds": entry.ttl_seconds,
            }
            path.write_text(json.dumps(payload, default=str), encoding="utf-8")
        except Exception:
            # A cache write failure must never break a request.
            pass

    def _load_disk(self, key: str) -> CacheEntry | None:
        path = self._disk_path(key)
        if path is None or not path.exists():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            entry = CacheEntry(
                value=raw["value"],
                stored_at=float(raw["stored_at"]),
                ttl_seconds=float(raw["ttl_seconds"]),
            )
            with self._lock:
                self._mem[key] = entry
            return entry
        except Exception:
            return None

    def clear(self) -> None:
        with self._lock:
            self._mem.clear()


# Shared instance used by all data-source clients.
response_cache = TTLCache(disk_dir=CACHE_DIR / "responses")
