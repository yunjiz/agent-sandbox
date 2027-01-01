from export import export


def test_export():
    assert export([{"id": 1, "name": "Anna Smith", "city": "Leeds", "phone": "0113"}]) == "id,name,city,phone\n1,Anna Smith,Leeds,0113\n"


def test_nobody():
    assert export([]) == "id,name,city,phone\n"
