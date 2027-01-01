"""When a scheduled job runs next."""
from datetime import datetime, timedelta


def next_run(expression, after):
    """The first minute after `after` (a datetime) that matches a cron expression."""
    raise NotImplementedError
