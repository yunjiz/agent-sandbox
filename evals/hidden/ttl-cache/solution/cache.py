"""A cache in memory with a limited size, whose entries also expire. See README.md."""
import threading
import time
from collections import OrderedDict


class Cache:
    def __init__(self, size, ttl, clock=time.monotonic):
        if type(size) is not int or size < 1:
            raise ValueError("size must be a whole number from 1")
        if not ttl > 0:
            raise ValueError("ttl must be more than 0")
        self._size, self._ttl, self._clock = size, ttl, clock
        self._entries = OrderedDict()  # key: (value, when it expires), least recently used first
        self._making = {}  # key: an event that is set when make() has ended
        self._lock = threading.Lock()
        self._stats = {"hits": 0, "misses": 0, "evictions": 0}

    def _live(self, key):
        entry = self._entries.get(key)
        if entry and entry[1] <= self._clock():
            del self._entries[key]
            return None
        return entry

    def _clean(self):
        now = self._clock()
        for key in [k for k, (_, end) in self._entries.items() if end <= now]:
            del self._entries[key]

    def _set(self, key, value, ttl):
        if key not in self._entries and len(self._entries) >= self._size:
            self._clean()
            if len(self._entries) >= self._size:
                self._entries.popitem(last=False)
                self._stats["evictions"] += 1
        self._entries[key] = (value, self._clock() + (self._ttl if ttl is None else ttl))
        self._entries.move_to_end(key)

    def set(self, key, value, ttl=None):
        with self._lock:
            self._set(key, value, ttl)

    def get(self, key, default=None):
        with self._lock:
            entry = self._live(key)
            self._stats["hits" if entry else "misses"] += 1
            if not entry:
                return default
            self._entries.move_to_end(key)
            return entry[0]

    def delete(self, key):
        with self._lock:
            return self._live(key) is not None and self._entries.pop(key) is not None

    def __len__(self):
        with self._lock:
            self._clean()
            return len(self._entries)

    def __contains__(self, key):
        with self._lock:
            return self._live(key) is not None

    def stats(self):
        with self._lock:
            return dict(self._stats)

    def get_or_make(self, key, make):
        while True:
            with self._lock:
                if entry := self._live(key):
                    self._entries.move_to_end(key)
                    return entry[0]
                busy = self._making.get(key)
                if not busy:
                    mine = self._making[key] = threading.Event()
                    break
            busy.wait()
        try:
            value = make()
            with self._lock:
                self._set(key, value, None)
            return value
        finally:
            with self._lock:
                del self._making[key]
            mine.set()
