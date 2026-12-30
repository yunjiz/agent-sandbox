"""Parse and format short durations such as '1h30m'."""
import re

UNITS = {"h": 3600, "m": 60, "s": 1}


def parse(text):
    """Return the number of seconds in a string like '1h30m' or '45s'."""
    total = 0
    for value, unit in re.findall(r"(\d+)([hms])", text):
        total = int(value) * UNITS[unit]
    return total
