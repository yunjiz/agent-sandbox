import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
import durations


def test_single_unit():
    assert durations.parse("45s") == 45


def test_combined_units():
    assert durations.parse("1h30m") == 5400


@pytest.mark.parametrize("bad", ["", "abc", "10", "5x", "1h junk"])
def test_invalid_input_raises(bad):
    with pytest.raises(ValueError):
        durations.parse(bad)


@pytest.mark.parametrize("seconds,text", [(0, "0s"), (45, "45s"), (5400, "1h30m"), (3661, "1h1m1s")])
def test_format(seconds, text):
    assert durations.format(seconds) == text
