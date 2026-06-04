"""Unit tests for services.cache.TTLCache."""

from services.cache import TTLCache


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


def test_producer_runs_once_within_ttl():
    clock = FakeClock()
    cache = TTLCache(clock=clock)
    calls = []

    def produce():
        calls.append(1)
        return "value"

    assert cache.get_or_set("k", 10, produce) == "value"
    assert cache.get_or_set("k", 10, produce) == "value"
    clock.advance(9)
    assert cache.get_or_set("k", 10, produce) == "value"
    assert len(calls) == 1  # still within TTL


def test_value_recomputed_after_expiry():
    clock = FakeClock()
    cache = TTLCache(clock=clock)
    seq = iter(["first", "second"])
    produce = lambda: next(seq)  # noqa: E731

    assert cache.get_or_set("k", 10, produce) == "first"
    clock.advance(11)
    assert cache.get_or_set("k", 10, produce) == "second"


def test_distinct_keys_are_independent():
    cache = TTLCache(clock=FakeClock())
    assert cache.get_or_set("a", 10, lambda: 1) == 1
    assert cache.get_or_set("b", 10, lambda: 2) == 2
    assert cache.get_or_set("a", 10, lambda: 99) == 1  # 'a' still cached


def test_invalidate_key_forces_recompute():
    cache = TTLCache(clock=FakeClock())
    assert cache.get_or_set("k", 100, lambda: "old") == "old"
    cache.invalidate("k")
    assert cache.get_or_set("k", 100, lambda: "new") == "new"


def test_invalidate_all():
    cache = TTLCache(clock=FakeClock())
    cache.get_or_set("a", 100, lambda: 1)
    cache.get_or_set("b", 100, lambda: 2)
    cache.invalidate()
    assert cache.get_or_set("a", 100, lambda: 10) == 10
    assert cache.get_or_set("b", 100, lambda: 20) == 20
