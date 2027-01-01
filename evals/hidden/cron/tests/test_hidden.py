import time
from datetime import datetime as d

import pytest

from cron import next_run


@pytest.mark.parametrize("expression, after, expected", [
    ("* * * * *", d(2026, 1, 1, 0, 0), d(2026, 1, 1, 0, 1)),
    ("* * * * *", d(2026, 1, 1, 0, 0, 59, 999), d(2026, 1, 1, 0, 1)),
    ("0 0 1 1 *", d(2026, 1, 1), d(2027, 1, 1)),
    ("59 23 31 12 *", d(2026, 12, 31, 23, 58, 30), d(2026, 12, 31, 23, 59)),
    ("10-40/10 9 * * *", d(2026, 1, 1, 9, 20), d(2026, 1, 1, 9, 30)),
    ("5,50 8,20 * * *", d(2026, 1, 1, 8, 50), d(2026, 1, 1, 20, 5)),
    ("0 0 31 * *", d(2026, 1, 31), d(2026, 3, 31)),
    ("0 12 * * 0", d(2026, 1, 1), d(2026, 1, 4, 12)),
    ("0 12 * * 7", d(2026, 1, 1), d(2026, 1, 4, 12)),
    ("0 12 * * 5-7", d(2026, 1, 3, 13), d(2026, 1, 4, 12)),
    ("0 9 * * mon-FRI", d(2026, 1, 2, 9), d(2026, 1, 5, 9)),
    ("0 0 1 feb,Aug *", d(2026, 2, 1), d(2026, 8, 1)),
    ("0 0 * MAR-MAY *", d(2026, 5, 31), d(2027, 3, 1)),
    ("  0   0  1  * * ", d(2026, 1, 1), d(2026, 2, 1)),
    ("0 0 29 2 *", d(2096, 2, 29), d(2104, 2, 29)),
])
def test_next(expression, after, expected):
    assert next_run(expression, after) == expected


def test_day_of_month_or_weekday():
    # 2026-01-13 is a Tuesday, and the first Friday after the 1st is the 2nd.
    assert next_run("0 0 13 * 5", d(2026, 1, 1)) == d(2026, 1, 2)
    assert next_run("0 0 13 * 5", d(2026, 1, 9)) == d(2026, 1, 13)
    assert next_run("0 0 1 * 1-5", d(2026, 1, 31)) == d(2026, 2, 1), "a Sunday, but the 1st"
    assert next_run("0 0 30 2 5", d(2026, 1, 1)) == d(2026, 2, 6), "30 February never comes, but Fridays do"


def test_a_star_with_a_step_is_not_a_restriction():
    # Odd days that are also Mondays: 2026-01-05, then the 19th.
    assert next_run("0 0 */2 * 1", d(2026, 1, 1)) == d(2026, 1, 5)
    assert next_run("0 0 */2 * 1", d(2026, 1, 5)) == d(2026, 1, 19)
    # The 13th if it is a Sunday, Tuesday, Thursday or Saturday.
    assert next_run("0 0 13 * */2", d(2026, 1, 13)) == d(2026, 6, 13)


@pytest.mark.parametrize("expression", [
    "", "* * * *", "* * * * * *", "60 * * * *", "* 24 * * *", "* * 0 * *", "* * 32 * *", "* * * 0 *", "* * * 13 *", "* * * * 8",
    "5-1 * * * *", "*/0 * * * *", "1,,2 * * * *", ",1 * * * *", "a * * * *", "-1 * * * *", "1.5 * * * *", "* * * MON *", "* * * * JAN",
    "1-2-3 * * * *", "*/ * * * *", "*/-5 * * * *", "0 0 30 2 *", "0 0 31 4,6,9,11 *"])
def test_wrong_expressions(expression):
    with pytest.raises(ValueError):
        next_run(expression, d(2026, 1, 1))


def test_quick():
    start = time.perf_counter()
    for _ in range(20):
        next_run("0 0 29 2 *", d(2096, 3, 1))
        with pytest.raises(ValueError):
            next_run("0 0 31 2 *", d(2026, 1, 1))
    assert time.perf_counter() - start < 5
