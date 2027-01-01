"""Invoices. The rules are in README.md."""
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def money(amount):
    return amount.quantize(CENT, ROUND_HALF_UP)


def line_amount(line):
    return money(Decimal(line["quantity"]) * Decimal(line["price"]))


def invoice(lines, vat_percent):
    """Returns the text of an invoice."""
    subtotal = sum((line_amount(line) for line in lines), Decimal(0))
    vat = money(subtotal * Decimal(vat_percent) / 100)
    out = [f"{line['name']}: {money(line_amount(line))}" for line in lines]
    out += [f"Subtotal: {money(subtotal)}", f"VAT {vat_percent}%: {money(vat)}", f"Total: {money(subtotal + vat)}"]
    return "\n".join(out)
