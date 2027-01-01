"""When a scheduled job runs next."""
import re
from datetime import datetime, timedelta

MONTHS = {name: n for n, name in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}
WEEKDAYS = {name: n for n, name in enumerate("SUN MON TUE WED THU FRI SAT".split())}
LIMITS = [(0, 59, {}), (0, 23, {}), (1, 31, {}), (1, 12, MONTHS), (0, 7, WEEKDAYS)]


def _values(field, low, high, names):
    def number(text):
        n = names.get(text.upper())
        if n is None:
            if not re.fullmatch(r"[0-9]+", text):
                raise ValueError(f"not a number: {text!r}")
            n = int(text)
        if not low <= n <= high:
            raise ValueError(f"{n} is not from {low} to {high}")
        return n

    found = set()
    for item in field.split(","):
        span, slash, step = item.partition("/")
        if span == "*":
            first, last = low, high
        elif "-" in span:
            a, b = span.split("-", 1)
            first, last = number(a), number(b)
            if first > last:
                raise ValueError(f"backwards: {span}")
        else:
            if slash:
                raise ValueError(f"a step needs * or a range: {item!r}")
            first = last = number(span)
        if slash and (not re.fullmatch(r"[0-9]+", step) or int(step) == 0):
            raise ValueError(f"wrong step: {item!r}")
        found.update(range(first, last + 1, int(step) if slash else 1))
    return found


def next_run(expression, after):
    """The first minute after `after` (a datetime) that matches a cron expression."""
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError("a cron expression has five fields")
    minutes, hours, days, months, weekdays = (_values(f, *limits) for f, limits in zip(fields, LIMITS))
    weekdays = {n % 7 for n in weekdays}
    either = not fields[2].startswith("*") and not fields[4].startswith("*")
    start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    day = start.replace(hour=0, minute=0)
    # Every combination of date and weekday comes back within 28 years, or 40 around a century without a leap day.
    for _ in range(366 * 41):
        if day.month in months:
            fits = day.day in days, day.isoweekday() % 7 in weekdays
            if any(fits) if either else all(fits):
                for hour in sorted(hours):
                    for minute in sorted(minutes):
                        if (moment := day.replace(hour=hour, minute=minute)) >= start:
                            return moment
        day += timedelta(days=1)
    raise ValueError(f"never matches: {expression}")
