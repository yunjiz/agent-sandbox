import threading
import time

import pytest

from cache import Cache


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


def test_expiry_is_exact_and_reading_does_not_help(clock):
    cache = Cache(5, 10, clock)
    cache.set("a", 1)
    clock.now += 9.5
    assert cache.get("a") == 1 and "a" in cache and len(cache) == 1
    clock.now += 0.5
    assert cache.get("a", "gone") == "gone" and "a" not in cache and len(cache) == 0


def test_setting_again_starts_a_new_life(clock):
    cache = Cache(5, 10, clock)
    cache.set("a", 1)
    clock.now += 8
    cache.set("a", 2)
    clock.now += 8
    assert cache.get("a") == 2


def test_a_life_of_its_own(clock):
    cache = Cache(5, 10, clock)
    cache.set("short", 1, ttl=2)
    cache.set("long", 1, ttl=50)
    clock.now += 2
    assert "short" not in cache and len(cache) == 1
    clock.now += 40
    assert cache.get("long") == 1


def test_least_recently_used_goes_first(clock):
    cache = Cache(3, 10, clock)
    for key in "abc":
        cache.set(key, key)
    cache.get("a")
    assert "b" in cache, "looking does not count as using"
    cache.set("d", "d")
    assert ["b" in cache, "a" in cache, "c" in cache, "d" in cache] == [False, True, True, True]
    cache.set("c", 2)
    cache.set("e", "e")
    assert "a" not in cache and "c" in cache
    assert cache.stats()["evictions"] == 2


def test_overwriting_evicts_nothing(clock):
    cache = Cache(2, 10, clock)
    cache.set("a", 1)
    cache.set("b", 1)
    cache.set("a", 2)
    assert len(cache) == 2 and cache.stats()["evictions"] == 0


def test_expired_entries_go_before_live_ones(clock):
    cache = Cache(3, 10, clock)
    cache.set("old", 1)
    cache.set("brief", 1, ttl=1)
    cache.get("old")
    cache.set("new", 1)
    cache.get("brief")
    clock.now += 1
    cache.set("more", 1)
    assert "old" in cache and "new" in cache and "more" in cache
    assert cache.stats()["evictions"] == 0


def test_none_is_a_value(clock):
    cache = Cache(2, 10, clock)
    cache.set("a", None)
    assert cache.get("a", "default") is None and "a" in cache
    calls = []
    for _ in range(3):
        assert cache.get_or_make("b", lambda: calls.append(1)) is None
    assert len(calls) == 1


def test_counting(clock):
    cache = Cache(2, 10, clock)
    cache.set("a", 1)
    cache.get("a"), cache.get("a"), cache.get("x"), "a" in cache, "x" in cache
    clock.now += 10
    cache.get("a")
    assert cache.stats() == {"hits": 2, "misses": 2, "evictions": 0}


def test_delete(clock):
    cache = Cache(3, 10, clock)
    cache.set("a", 1)
    cache.set("b", 1)
    assert (cache.delete("a"), cache.delete("a"), cache.delete("x")) == (True, False, False)
    clock.now += 10
    assert cache.delete("b") is False


@pytest.mark.parametrize("size, ttl", [(0, 1), (-1, 1), (1.5, 1), (1, 0), (1, -1)])
def test_wrong_settings(size, ttl):
    with pytest.raises(ValueError):
        Cache(size, ttl)


def together(*functions):
    """Runs each function in its own thread. Fails if one hangs."""
    threads = [threading.Thread(target=f, daemon=True) for f in functions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive(), "it hangs"


def test_make_runs_once(clock):
    cache, calls, got = Cache(5, 10, clock), [], []

    def make():
        calls.append(1)
        time.sleep(0.2)
        return "made"

    together(*[lambda: got.append(cache.get_or_make("k", make))] * 8)
    assert (len(calls), got) == (1, ["made"] * 8)


def test_other_keys_do_not_wait(clock):
    cache, began, finish = Cache(5, 10, clock), threading.Event(), threading.Event()
    cache.set("ready", 1)

    def slow():
        began.set()
        assert finish.wait(4), "another key had to wait"
        return "slow"

    def others():
        assert began.wait(4)
        assert cache.get("ready") == 1 and cache.get_or_make("other", lambda: 2) == 2
        cache.set("third", 3)
        finish.set()

    together(lambda: cache.get_or_make("slow", slow), others)
    assert finish.is_set() and cache.get("slow") == "slow"


def test_a_failure_goes_to_its_caller_only(clock):
    cache, failed, got, began = Cache(5, 10, clock), [], [], threading.Event()

    def broken():
        began.set()
        time.sleep(0.2)
        raise KeyError("broken")

    def first():
        try:
            cache.get_or_make("k", broken)
        except KeyError:
            failed.append(1)

    def second():
        assert began.wait(4)
        got.append(cache.get_or_make("k", lambda: "fine"))

    together(first, second, second)
    assert (failed, got, cache.get("k")) == ([1], ["fine", "fine"], "fine")


def test_many_threads(clock):
    cache, wrong = Cache(10, 10, clock), []

    def work():
        try:
            for i in range(3000):
                cache.set(i % 17, i)
                cache.get((i * 7) % 17)
                cache.delete((i * 3) % 17)
                if len(cache) > 10:
                    wrong.append(len(cache))
        except Exception as e:
            wrong.append(e)

    together(*[work] * 6)
    assert not wrong
