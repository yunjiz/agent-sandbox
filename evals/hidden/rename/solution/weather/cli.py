"""python -m weather.cli 68F prints 20.0C, and the other way round."""
import sys

from weather import convert

CONVERTERS = {"C": (convert.celsius_to_fahrenheit, "F"), "F": (convert.fahrenheit_to_celsius, "C")}


def main(argv):
    value, unit = float(argv[0][:-1]), argv[0][-1].upper()
    function, other = CONVERTERS[unit]
    print(f"{function(value):.1f}{other}")


if __name__ == "__main__":
    main(sys.argv[1:])
