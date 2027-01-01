from datetime import datetime

from cron import next_run


def test_every_quarter():
    assert next_run("*/15 * * * *", datetime(2026, 1, 1, 10, 7)) == datetime(2026, 1, 1, 10, 15)


def test_every_day():
    assert next_run("30 6 * * *", datetime(2026, 1, 1, 7, 0)) == datetime(2026, 1, 2, 6, 30)
