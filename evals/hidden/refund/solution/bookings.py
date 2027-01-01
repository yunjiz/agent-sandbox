"""Bookings for guided tours. All amounts are in cents."""
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass
class Booking:
    price: int
    starts: datetime
    people: int = 1


def total(booking):
    """What the customer paid."""
    return booking.price * booking.people


def refund(booking, cancelled):
    """What the customer gets back after cancelling."""
    paid, left = max(total(booking) - 250, 0), booking.starts - cancelled
    if left >= timedelta(days=7):
        return paid
    return paid // 2 if left >= timedelta(hours=48) else 0
