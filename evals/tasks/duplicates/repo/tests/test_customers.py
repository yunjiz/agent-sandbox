import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from customers import merge


def test_different_customers_stay():
    rows = [{"name": "Ann", "email": "ann@example.com", "phone": "1", "updated": "2026-01-01"},
            {"name": "Bob", "email": "bob@example.com", "phone": "2", "updated": "2026-01-01"}]
    assert merge(rows) == rows
