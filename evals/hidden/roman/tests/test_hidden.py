import pytest

from roman import from_roman, to_roman


def test_every_number():
    assert [from_roman(to_roman(n)) for n in range(1, 4000)] == list(range(1, 4000))


@pytest.mark.parametrize("text", ["", "IIII", "IC", "VV", "IXI", "XM", "MMMM", "IIX", "VX", "A", "I I", "12", "CMC", "LL"])
def test_wrong_numerals(text):
    with pytest.raises(ValueError):
        from_roman(text)
