"""The monthly statement for the accountant, where money that went out is in brackets."""
from money import format_money


def statement(entries):
    """entries: (date, cents) pairs."""
    return "\n".join(f"{date}  {format_money(cents, brackets=True, zero='-'):>14}" for date, cents in entries)
