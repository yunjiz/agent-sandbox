"""Writes the customers to a file that our partner imports every night."""
import json
import sys

COLUMNS = ["id", "name", "city", "phone"]


def export(customers):
    rows = [",".join(COLUMNS)]
    for customer in customers:
        rows.append(",".join(str(customer.get(column)) for column in COLUMNS))
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        sys.stdout.write(export(json.load(f)))
