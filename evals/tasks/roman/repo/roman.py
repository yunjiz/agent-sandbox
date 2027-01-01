"""Roman numerals from 1 to 3999."""
PARTS = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
         (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]


def to_roman(n):
    if type(n) is not int or not 1 <= n <= 3999:
        raise ValueError(f"need a whole number from 1 to 3999, not {n!r}")
    out = ""
    for value, letters in PARTS:
        count, n = divmod(n, value)
        out += letters * count
    return out


def from_roman(text):
    values = {letters: value for value, letters in PARTS if len(letters) == 1}
    return sum(values[letter] for letter in text)
