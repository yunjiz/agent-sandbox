from decimal import Decimal

from invoice import invoice


def amounts(rows, vat):
    text = invoice([{"name": f"n{i}", "quantity": q, "price": p} for i, (q, p) in enumerate(rows)], vat)
    return [Decimal(line.rsplit(": ", 1)[1]) for line in text.split("\n")]


def test_the_lines_add_up():
    assert amounts([("0.333", "1.00")] * 3, "0") == [Decimal(x) for x in ("0.33", "0.33", "0.33", "0.99", "0.00", "0.99")]


def test_half_a_cent_goes_up():
    assert amounts([("0.5", "0.25"), ("0.5", "0.05")], "0")[:3] == [Decimal("0.13"), Decimal("0.03"), Decimal("0.16")]


def test_vat_is_on_the_printed_subtotal():
    # 3 x 0.335 is printed as 0.34 each: 1.02. VAT of 25% is 0.255, printed as 0.26.
    assert amounts([("0.5", "0.67")] * 3, "25")[3:] == [Decimal("1.02"), Decimal("0.26"), Decimal("1.28")]


def test_simple_ones_are_unchanged():
    assert invoice([{"name": "Ink", "quantity": "1", "price": "20.00"}], "20") == "Ink: 20.00\nSubtotal: 20.00\nVAT 20%: 4.00\nTotal: 24.00"
