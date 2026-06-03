"""A tiny in-process TTL cache.

Used to avoid recomputing expensive, slowly-changing, request-independent
queries (e.g. the homepage weekly leaderboard) on every page load. It is
per-process, so with multiple workers each keeps its own short-lived copy --
fine for data that tolerates a few seconds of staleness. Not a substitute for a
shared cache (Redis) if strict cross-worker consistency is ever required.
"""

import threading
import time


class TTLCache:
    def __init__(self, clock=time.monotonic):
        self._store = {}
        self._lock = threading.Lock()
        self._clock = clock

    def get_or_set(self, key, ttl, producer):
        """Return the cached value for ``key``, or compute it with ``producer``.

        ``producer`` is called (outside the lock) on a miss or once the entry is
        older than ``ttl`` seconds, and its result is cached for the next ``ttl``
        seconds.
        """
        now = self._clock()
        with self._lock:
            entry = self._store.get(key)
            if entry is not None and entry[0] > now:
                return entry[1]
        value = producer()
        with self._lock:
            self._store[key] = (self._clock() + ttl, value)
        return value

    def invalidate(self, key=None):
        """Drop one key, or the whole cache when ``key`` is None."""
        with self._lock:
            if key is None:
                self._store.clear()
            else:
                self._store.pop(key, None)


# Shared instance for request-independent, slowly-changing query results.
query_cache = TTLCache()
