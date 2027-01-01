"""Bookings for guided tours. All amounts are in cents."""
from dataclasses import dataclass
from datetime import datetime


@dataclass
class Booking:
    price: int
    starts: datetime
    people: int = 1


def total(booking):
    """What the customer paid."""
    return booking.price * booking.people
