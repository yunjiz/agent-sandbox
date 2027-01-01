from cache import Cache


def test_stores_values():
    cache = Cache(2, 10)
    cache.set("a", 1)
    assert cache.get("a") == 1 and cache.get("b") is None and len(cache) == 1


def test_size():
    cache = Cache(2, 10)
    for key in "abc":
        cache.set(key, key)
    assert cache.get("a") is None and cache.get("c") == "c"
