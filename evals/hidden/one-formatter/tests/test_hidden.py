from pathlib import Path

from bank import bank_rows
from bill import bill
from statement import statement


def test_bill():
    assert bill([("Desk", 123456789), ("Refund", -123450), ("Gift", 0), ("Fee", -5)]) == (
        "Desk: €1,234,567.89\nRefund: -€1,234.50\nGift: €0.00\nFee: -€0.05\nTotal: €1,233,333.34")


def test_statement():
    assert statement([("a", 0), ("b", -123450), ("c", 123450), ("d", -5)]) == (
        "a               -\nb     (€1,234.50)\nc       €1,234.50\nd         (€0.05)")


def test_bank():
    assert bank_rows([("a", 123456789), ("b", -123450), ("c", 0), ("d", -5)]) == [
        "a;1234567.89;EUR", "b;-1234.50;EUR", "c;0.00;EUR", "d;-0.05;EUR"]


def test_only_one_formatter():
    import money
    assert callable(money.format_money)
    for file in ("bill.py", "statement.py", "bank.py"):
        text = Path(file).read_text()
        assert "_fmt" not in text and "format_money" in text and "100" not in text, file
