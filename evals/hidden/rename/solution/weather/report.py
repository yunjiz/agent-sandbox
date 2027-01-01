"""A short weather report."""
from weather.convert import celsius_to_fahrenheit


def line(city, celsius):
    return f"{city}: {celsius:.0f} °C ({celsius_to_fahrenheit(celsius):.0f} °F)"


def report(readings):
    warmest = max(readings, key=lambda r: celsius_to_fahrenheit(r[1]))
    return "\n".join([line(*r) for r in readings] + [f"Warmest: {warmest[0]}"])
