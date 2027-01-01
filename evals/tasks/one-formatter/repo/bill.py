"""Bills for customers."""


def _fmt(cents):
    sign = "-" if cents < 0 else ""
    return f"{sign}€{abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def bill(items):
    """items: (name, cents) pairs."""
    return "\n".join([f"{name}: {_fmt(cents)}" for name, cents in items] + [f"Total: {_fmt(sum(c for _, c in items))}"])
