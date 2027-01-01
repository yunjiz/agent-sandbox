import re
import warnings
from pathlib import Path

import pytest

from weather import convert
from weather.cli import main
from weather.report import report


def test_new_names():
    assert convert.celsius_to_fahrenheit(100) == 212 and convert.fahrenheit_to_celsius(212) == 100


def test_old_names_still_work_with_a_warning():
    with pytest.warns(DeprecationWarning):
        assert convert.c2f(100) == 212
    with pytest.warns(DeprecationWarning):
        assert convert.f2c(212) == 100


def test_nothing_else_uses_the_old_names(capsys):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert report([("Oslo", 5), ("Rome", 25)]) == "Oslo: 5 °C (41 °F)\nRome: 25 °C (77 °F)\nWarmest: Rome"
        main(["68F"])
        main(["20c"])
    assert capsys.readouterr().out == "20.0C\n68.0F\n"
    for file in ("report", "cli"):
        assert not re.search(r"c2f|f2c", Path(f"weather/{file}.py").read_text())
