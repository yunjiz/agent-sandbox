"""How amounts of money are written."""


def format_money(cents, *, symbol="€", thousands=",", brackets=False, zero=None):
    """brackets: (€1.00) instead of -€1.00. zero: what to write for nothing at all."""
    if cents == 0 and zero is not None:
        return zero
    whole = f"{abs(cents) // 100:,}".replace(",", thousands)
    text = f"{symbol}{whole}.{abs(cents) % 100:02d}"
    if cents >= 0:
        return text
    return f"({text})" if brackets else f"-{text}"
