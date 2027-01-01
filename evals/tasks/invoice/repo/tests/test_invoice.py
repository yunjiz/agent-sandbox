from invoice import invoice


def test_invoice():
    text = invoice([{"name": "Paper", "quantity": "3", "price": "4.50"}, {"name": "Ink", "quantity": "1", "price": "20.00"}], "20")
    assert text == "Paper: 13.50\nInk: 20.00\nSubtotal: 33.50\nVAT 20%: 6.70\nTotal: 40.20"


def test_part_of_a_unit():
    assert "Cable: 1.05" in invoice([{"name": "Cable", "quantity": "0.7", "price": "1.50"}], "0")


def test_nothing():
    assert invoice([], "20") == "Subtotal: 0.00\nVAT 20%: 0.00\nTotal: 0.00"
