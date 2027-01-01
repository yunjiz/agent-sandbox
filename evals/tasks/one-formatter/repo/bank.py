"""Rows for the bank, which accepts neither a currency sign nor thousands separators."""


def _fmt(cents):
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def bank_rows(payments):
    """payments: (account, cents) pairs."""
    return [f"{account};{_fmt(cents)};EUR" for account, cents in payments]
