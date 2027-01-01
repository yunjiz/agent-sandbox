"""Bills for customers."""
from money import format_money


def bill(items):
    """items: (name, cents) pairs."""
    return "\n".join([f"{name}: {format_money(cents)}" for name, cents in items] + [f"Total: {format_money(sum(c for _, c in items))}"])
