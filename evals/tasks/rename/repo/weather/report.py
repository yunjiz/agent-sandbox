"""A short weather report."""
from weather.convert import c2f


def line(city, celsius):
    return f"{city}: {celsius:.0f} °C ({c2f(celsius):.0f} °F)"


def report(readings):
    warmest = max(readings, key=lambda r: c2f(r[1]))
    return "\n".join([line(*r) for r in readings] + [f"Warmest: {warmest[0]}"])
