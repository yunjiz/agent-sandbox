# Cache

`Cache(size, ttl, clock=time.monotonic)`: `size` is the most entries it holds, a whole number from 1. `ttl` is how many seconds
an entry lives, more than 0. Anything else raises ValueError. `clock` is a function that returns the current time in seconds.

| Call | What it does |
|---|---|
| `set(key, value, ttl=None)` | Stores a value. Its life begins now, also when the key was there already. `ttl` replaces the usual life for this entry |
| `get(key, default=None)` | The value, or `default` if it is missing or has expired. Reading does not make an entry live longer |
| `delete(key)` | Removes an entry. Returns whether there was a live one |
| `len(cache)` | How many live entries there are |
| `key in cache` | Whether there is a live entry. This does not count as using it, and not as a hit or miss |
| `get_or_make(key, make)` | The value. If there is none, calls `make()`, stores what it returns and returns that |
| `stats()` | A dictionary with `hits`, `misses` and `evictions` since the start. `get` counts one hit or one miss |

- An entry has expired as soon as its `ttl` has passed: with a `ttl` of 10, it is gone exactly 10 seconds after `set`.
- If a new key does not fit, expired entries go first. Only if there are none, the entry that was not used for the longest time
  is evicted. `get` that finds a value, `get_or_make` and `set` use an entry. Only live entries count as evictions.
- Stored values may be None. `get_or_make` must not call `make` again for a stored None.
- If several threads call `get_or_make` for the same missing key at the same time, `make` runs once and all get its value.
  Meanwhile, calls for other keys must not have to wait. If `make` raises an exception, the thread that called it gets it,
  nothing is stored, and one of the waiting threads tries again with its own `make`.
