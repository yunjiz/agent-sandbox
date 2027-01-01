import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bookings import Booking, total


def test_total():
    assert total(Booking(4500, datetime(2026, 5, 1, 10), people=2)) == 9000
