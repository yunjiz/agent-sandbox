from weather.cli import main
from weather.report import report


def test_report():
    assert report([("Oslo", 5), ("Rome", 25)]) == "Oslo: 5 °C (41 °F)\nRome: 25 °C (77 °F)\nWarmest: Rome"


def test_command(capsys):
    main(["68F"])
    assert capsys.readouterr().out == "20.0C\n"
