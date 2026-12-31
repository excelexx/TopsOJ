"""Shared (Redis) level of services.cache.TTLCache, with an in-process fake Redis."""
import threading
import time

import pytest

from services.cache import TTLCache


class FakeRedis:
    def __init__(self):
        self.data, self.lock = {}, threading.Lock()

    def get(self, key):
        with self.lock:
            item = self.data.get(key)
            if item is None or (item[1] and item[1] < time.time()):
                self.data.pop(key, None)
                return None
            return item[0]

    def set(self, key, value, nx=False, px=None):
        with self.lock:
            live = self.data.get(key)
            if nx and live is not None and not (live[1] and live[1] < time.time()):
                return None
            if isinstance(value, str):
                value = value.encode()
            self.data[key] = (value, time.time() + px / 1000 if px else None)
            return True

    def delete(self, *keys):
        with self.lock:
            for key in keys:
                self.data.pop(key, None)

    def scan_iter(self, match=None, count=None):
        prefix = match.rstrip("*")
        return [k for k in list(self.data) if k.startswith(prefix)]


def _cache(fake):
    c = TTLCache(redis_url="redis://fake")
    c._redis = fake
    return c


def test_workers_share_one_computation():
    fake = FakeRedis()
    calls = []
    a, b = _cache(fake), _cache(fake)
    assert a.get_or_set("k", 60, lambda: calls.append(1) or "v") == "v"
    assert b.get_or_set("k", 60, lambda: calls.append(1) or "other") == "v"
    assert len(calls) == 1


def test_stale_value_is_served_while_one_worker_refreshes(monkeypatch):
    fake = FakeRedis()
    a, b = _cache(fake), _cache(fake)
    a.get_or_set("k", 60, lambda: "old")
    # Age the shared entry past its TTL and drop both local copies.
    raw = fake.data["topsoj:qc:k"]
    import pickle
    computed_at, value = pickle.loads(raw[0])
    fake.data["topsoj:qc:k"] = (pickle.dumps((computed_at - 120, value)), raw[1])
    a._store.clear()
    b._store.clear()

    started, release, calls = threading.Event(), threading.Event(), []

    def slow():
        calls.append(1)
        started.set()
        release.wait(20)
        return "new"

    assert a.get_or_set("k", 60, slow) == "old"   # served stale immediately
    assert started.wait(10)
    assert b.get_or_set("k", 60, slow) == "old"   # second worker does not recompute
    release.set()
    deadline = time.time() + 20
    while time.time() < deadline and b.get_or_set("k", 60, slow) != "new":
        b._store.clear()
        time.sleep(0.02)
    assert b.get_or_set("k", 60, slow) == "new"
    assert len(calls) == 1


@pytest.mark.parametrize("stale", [False, True], ids=["cold", "stale"])
def test_worker_rechecks_after_a_peer_finishes_before_locking(stale, monkeypatch):
    fake = FakeRedis()
    worker, peer = _cache(fake), _cache(fake)
    calls = []
    lock_attempts = []
    if stale:
        worker._shared_set(fake, "k", 60, time.time() - 120, "old")

    # A peer publishes between this worker's first read and its lock attempt.
    original_set = fake.set

    def finish_then_lock(key, value, nx=False, px=None):
        if nx:
            lock_attempts.append(key)
            peer._shared_set(fake, "k", 60, time.time(), "fresh")
        return original_set(key, value, nx=nx, px=px)

    monkeypatch.setattr(fake, "set", finish_then_lock)
    monkeypatch.setattr(
        worker, "_refresh_in_background", lambda *args: calls.append("refresh")
    )
    assert worker.get_or_set("k", 60, lambda: calls.append("produce")) == "fresh"
    assert calls == []
    assert "topsoj:qc:lock:k" not in fake.data
    fake.delete("topsoj:qc:k")
    assert worker.get_or_set("k", 60, lambda: "missing") == "fresh"
    assert lock_attempts == ["topsoj:qc:lock:k"]


def test_worker_falls_back_if_recheck_fails_after_locking(monkeypatch):
    fake = FakeRedis()
    worker = _cache(fake)
    original_get = fake.get

    def fail_recheck(key):
        if key == "topsoj:qc:k" and original_get("topsoj:qc:lock:k") is not None:
            raise ConnectionError("recheck failed")
        return original_get(key)

    monkeypatch.setattr(fake, "get", fail_recheck)
    assert worker.get_or_set("k", 60, lambda: "local") == "local"
    assert worker.get_or_set("k", 60, lambda: "unexpected") == "local"
    assert "topsoj:qc:k" not in fake.data
    assert "topsoj:qc:lock:k" not in fake.data


def test_redis_outage_falls_back_to_local(monkeypatch):
    class Down:
        def get(self, key):
            raise ConnectionError("down")

    c = TTLCache(redis_url="redis://fake")
    c._redis = Down()
    assert c.get_or_set("k", 60, lambda: 5) == 5
    assert c.get_or_set("k", 60, lambda: 6) == 5  # local copy still used


def test_invalidate_clears_shared_entry():
    fake = FakeRedis()
    a, b = _cache(fake), _cache(fake)
    a.get_or_set("k", 60, lambda: 1)
    a.invalidate("k")
    assert b.get_or_set("k", 60, lambda: 2) == 2
