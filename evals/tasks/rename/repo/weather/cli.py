"""python -m weather.cli 68F prints 20.0C, and the other way round."""
import sys

from weather import convert

CONVERTERS = {"C": ("f", "F"), "F": ("c", "C")}


def main(argv):
    value, unit = float(argv[0][:-1]), argv[0][-1].upper()
    short, other = CONVERTERS[unit]
    function = getattr(convert, f"{unit.lower()}2{short}")
    print(f"{function(value):.1f}{other}")


if __name__ == "__main__":
    main(sys.argv[1:])
