"""Writes the customers to a file that our partner imports every night."""
import csv
import io
import json
import sys

COLUMNS = ["id", "name", "city", "phone"]


def export(customers):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for customer in customers:
        writer.writerow([customer.get(column) for column in COLUMNS])  # None becomes an empty field
    return out.getvalue()


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        sys.stdout.write(export(json.load(f)))
