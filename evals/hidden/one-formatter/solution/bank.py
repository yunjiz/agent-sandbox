"""Rows for the bank, which accepts neither a currency sign nor thousands separators."""
from money import format_money


def bank_rows(payments):
    """payments: (account, cents) pairs."""
    return [f"{account};{format_money(cents, symbol='', thousands='')};EUR" for account, cents in payments]
