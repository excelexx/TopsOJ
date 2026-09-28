"""A small TTL cache, optionally shared across workers through Redis.

Used to avoid recomputing expensive, slowly-changing, request-independent
queries (e.g. the homepage weekly leaderboard) on every page load.

Without a Redis URL it is purely per-process: each gunicorn worker keeps its
own short-lived copy, so N workers compute every entry N times per TTL.

With ``TOPSOJ_CACHE_REDIS_URL`` set (production: the non-persistent LRU
instance, redis://127.0.0.1:6379/1) there is a second, shared level:

  * a miss in the worker's own memory reads Redis before computing;
  * only one worker computes a missing entry (a short Redis lock); the others
    wait briefly for its result instead of all running the same aggregate at
    once when the entry expires under load;
  * an entry is never served older than its TTL: the worker-local copy
    expires when the shared entry was *computed* + ttl, not when it was read.

Redis is an accelerator only. Any Redis error falls back to computing the
value locally, so the site keeps working if the cache instance is down.
"""

import logging
import os
import pickle
import threading
import time
import uuid

logger = logging.getLogger("TOPSOJ")

_LOCK_TTL_MS = 30_000
_WAIT_FOR_PEER_S = 2.0
_RETRY_REDIS_AFTER_S = 30.0


class TTLCache:
    def __init__(self, clock=time.monotonic, redis_url=None, prefix="topsoj:qc:"):
        self._store = {}
        self._lock = threading.Lock()
        self._clock = clock
        self._redis_url = redis_url
        self._redis = None
        self._redis_down_until = 0.0
        self._prefix = prefix

    # -- shared level -------------------------------------------------------
    def _client(self):
        if not self._redis_url or time.monotonic() < self._redis_down_until:
            return None
        if self._redis is None:
            import redis

            self._redis = redis.Redis.from_url(
                self._redis_url, socket_timeout=0.25, socket_connect_timeout=0.25
            )
        return self._redis

    def _redis_failed(self, exc):
        # Skip Redis for a while instead of paying a timeout on every lookup.
        self._redis_down_until = time.monotonic() + _RETRY_REDIS_AFTER_S
        logger.warning("query cache: Redis unavailable (%s); using local cache", exc,
                       extra={"section": "perf"})

    def _shared_get(self, client, key):
        raw = client.get(self._prefix + key)
        if raw is None:
            return None
        computed_at, value = pickle.loads(raw)
        return computed_at, value

    def _shared_set(self, client, key, ttl, computed_at, value):
        data = pickle.dumps((computed_at, value), protocol=pickle.HIGHEST_PROTOCOL)
        client.set(self._prefix + key, data, px=max(1, int(ttl * 1000)))

    def _remember(self, key, ttl, computed_at, value):
        remaining = ttl - (time.time() - computed_at)
        if remaining > 0:
            with self._lock:
                self._store[key] = (self._clock() + remaining, value)

    # -- public API ---------------------------------------------------------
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

        client = self._client()
        if client is None:
            value = producer()
            with self._lock:
                self._store[key] = (self._clock() + ttl, value)
            return value

        try:
            hit = self._shared_get(client, key)
            if hit is not None:
                self._remember(key, ttl, *hit)
                return hit[1]
            token = uuid.uuid4().hex
            lock_key = self._prefix + "lock:" + key
            owner = client.set(lock_key, token, nx=True, px=_LOCK_TTL_MS)
            if not owner:
                deadline = time.monotonic() + _WAIT_FOR_PEER_S
                while time.monotonic() < deadline:
                    time.sleep(0.02)
                    hit = self._shared_get(client, key)
                    if hit is not None:
                        self._remember(key, ttl, *hit)
                        return hit[1]
        except Exception as exc:  # Redis trouble never breaks a page
            self._redis_failed(exc)
            client = None
            owner = False

        computed_at = time.time()
        value = producer()
        with self._lock:
            self._store[key] = (self._clock() + ttl, value)
        if client is not None:
            try:
                self._shared_set(client, key, ttl, computed_at, value)
                if owner:
                    client.delete(lock_key)
            except Exception as exc:
                self._redis_failed(exc)
        return value

    def invalidate(self, key=None):
        """Drop one key, or the whole cache when ``key`` is None."""
        with self._lock:
            if key is None:
                self._store.clear()
            else:
                self._store.pop(key, None)
        client = self._client()
        if client is None:
            return
        try:
            if key is None:
                keys = list(client.scan_iter(match=self._prefix + "*", count=500))
                if keys:
                    client.delete(*keys)
            else:
                client.delete(self._prefix + key)
        except Exception as exc:
            self._redis_failed(exc)


# Shared instance for request-independent, slowly-changing query results.
query_cache = TTLCache(redis_url=os.environ.get("TOPSOJ_CACHE_REDIS_URL") or None)
