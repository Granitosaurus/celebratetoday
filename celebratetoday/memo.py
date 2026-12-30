"""A small in-memory cache for things read from the database that many requests share.

An entry is good until anything is written through `db.connect` (the app is one process, so
that is every write it makes) or `MAX_AGE_SECONDS` pass, which covers what is written from
outside, by `ct` commands in the container. See "Caching" in NOTES.md.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any

MAX_AGE_SECONDS = 30


class Memo:
    """The last `size` values used, each loaded once however many requests want it at the same
    time. What it returns is shared between requests: never change it."""

    def __init__(self, size: int) -> None:
        self.size = size
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, tuple[int, float, Any]] = OrderedDict()
        self._loading: dict[Hashable, threading.Lock] = {}

    def _find(self, key: Hashable, writes: int) -> tuple[Any] | None:
        with self._lock:
            hit = self._entries.get(key)
            if hit and hit[0] >= writes and time.monotonic() - hit[1] < MAX_AGE_SECONDS:
                self._entries.move_to_end(key)
                return (hit[2],)
        return None

    def get(self, key: Hashable, writes: int, load: Callable[[], Any]) -> Any:
        """The value for `key`, from `load()` if there is none yet. `writes` is `db.writes()`
        from *before* the caller's `db.read()` began: taken later, it could count a write that
        the caller's snapshot doesn't have, and old data would pass for new."""
        if hit := self._find(key, writes):
            return hit[0]
        with self._lock:
            loading = self._loading.setdefault(key, threading.Lock())
        with loading:
            if hit := self._find(key, writes):  # another request loaded it meanwhile
                return hit[0]
            started = time.monotonic()
            try:
                value = load()
            finally:
                with self._lock:
                    self._loading.pop(key, None)
            with self._lock:
                old = self._entries.get(key)
                if not old or old[0] <= writes:
                    self._entries[key] = (writes, started, value)
                    self._entries.move_to_end(key)
                    while len(self._entries) > self.size:
                        self._entries.popitem(last=False)
            return value
