import pytest

from roman import from_roman, to_roman


def test_writing():
    assert [to_roman(n) for n in (1, 4, 9, 1994)] == ["I", "IV", "IX", "MCMXCIV"]


def test_reading():
    assert [from_roman(t) for t in ("I", "VI", "IX", "XL", "MCMXCIV")] == [1, 6, 9, 40, 1994]


def test_only_small_numbers():
    with pytest.raises(ValueError):
        to_roman(4000)
