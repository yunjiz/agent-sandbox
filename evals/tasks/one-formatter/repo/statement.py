"""The monthly statement for the accountant, where money that went out is in brackets."""


def _fmt(cents):
    if cents == 0:
        return "-"
    text = f"€{abs(cents) // 100:,}.{abs(cents) % 100:02d}"
    return f"({text})" if cents < 0 else text


def statement(entries):
    """entries: (date, cents) pairs."""
    return "\n".join(f"{date}  {_fmt(cents):>14}" for date, cents in entries)
