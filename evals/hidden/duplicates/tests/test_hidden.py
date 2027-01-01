import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from customers import merge


def row(name, email, phone="", updated="2026-01-01"):
    return {"name": name, "email": email, "phone": phone, "updated": updated}


def test_the_email_decides():
    assert len(merge([row("Ann", "ann@x.com"), row("A. Smith", " ANN@x.com ")])) == 1
    assert len(merge([row("Ann", "ann@x.com", "1"), row("Ann", "ann@y.com", "1")])) == 2
    assert len(merge([row("Ann", "", "1"), row("Ann", "", "1")])) == 2


def test_the_newest_wins_and_keeps_its_place():
    old, other, new = row("Old", "a@x.com", "1"), row("Bob", "b@x.com", "2"), row("New", "A@x.com", "3", "2026-02-01")
    assert merge([old, other, new]) == [new, other]
    assert merge([new, other, old]) == [new, other]
    assert merge([row("First", "a@x.com", "1"), row("Second", "a@x.com", "2")]) == [row("Second", "a@x.com", "2")]


def test_a_missing_phone_comes_from_an_older_row():
    rows = [row("A", "a@x.com", "1", "2026-01-01"), row("A", "a@x.com", "2", "2026-02-01"), row("A", "a@x.com", "", "2026-03-01")]
    assert merge(rows) == [row("A", "a@x.com", "2", "2026-03-01")]
