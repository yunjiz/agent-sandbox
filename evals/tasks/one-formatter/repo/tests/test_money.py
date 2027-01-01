from bank import bank_rows
from bill import bill
from statement import statement


def test_bill():
    assert bill([("Desk", 123450), ("Lamp", 1999)]) == "Desk: €1,234.50\nLamp: €19.99\nTotal: €1,254.49"


def test_statement():
    assert statement([("2026-01-02", 1000)]) == "2026-01-02          €10.00"


def test_bank():
    assert bank_rows([("NL01", 1000)]) == ["NL01;10.00;EUR"]
