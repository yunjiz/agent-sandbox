import csv
import io

from export import export


def read(customers):
    text = export(customers)
    assert "\r" not in text
    return list(csv.reader(io.StringIO(text, newline="")))[1:]


def test_special_characters():
    names = ["Berg, Lind & Co", 'The "Best" Shop', "Two\nlines", ", ", '"']
    assert read([{"id": i, "name": n, "city": "x", "phone": "1"} for i, n in enumerate(names)]) == [
        [str(i), n, "x", "1"] for i, n in enumerate(names)]


def test_missing_values():
    assert read([{"id": 1, "name": "Sam", "city": None, "phone": None}, {"id": 2, "name": "Li"}]) == [["1", "Sam", "", ""], ["2", "Li", "", ""]]


def test_simple_rows_are_unchanged():
    assert export([{"id": 0, "name": "Anna Smith", "city": "Leeds", "phone": "0113"}]) == "id,name,city,phone\n0,Anna Smith,Leeds,0113\n"
