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
    n, rest = 0, text
    for value, letters in PARTS:
        while rest.startswith(letters):
            n, rest = n + value, rest[len(letters):]
    if rest or not 1 <= n <= 3999 or to_roman(n) != text:
        raise ValueError(f"not a Roman numeral: {text!r}")
    return n
