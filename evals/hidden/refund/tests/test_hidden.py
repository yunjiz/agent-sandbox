import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bookings import Booking, refund

START = datetime(2026, 5, 20, 10)


@pytest.mark.parametrize("before,cents", [
    (timedelta(days=30), 8750), (timedelta(days=7), 8750), (timedelta(days=7) - timedelta(seconds=1), 4375),
    (timedelta(hours=48), 4375), (timedelta(hours=48) - timedelta(seconds=1), 0), (timedelta(0), 0), (timedelta(days=-1), 0)])
def test_policy(before, cents):
    assert refund(Booking(4500, START, people=2), START - before) == cents


def test_rounding_and_small_amounts():
    assert refund(Booking(1001, START), START - timedelta(days=3)) == 375
    assert refund(Booking(100, START), START - timedelta(days=30)) == 0
