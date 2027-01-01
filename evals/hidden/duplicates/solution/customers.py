"""Reads customers from the files that our shops send."""


def merge(rows):
    """Returns the customers to store. A row is a dictionary with name, email, phone and updated, a date like 2026-05-01."""
    groups = {}
    for n, row in enumerate(rows):
        groups.setdefault(row["email"].strip().lower() or n, []).append(row)
    merged = []
    for group in groups.values():
        newest = sorted(enumerate(group), key=lambda e: (e[1]["updated"], e[0]), reverse=True)
        merged.append({**newest[0][1], "phone": next((r["phone"] for _, r in newest if r["phone"]), newest[0][1]["phone"])})
    return merged
