"""Temperatures in different units."""
import warnings


def celsius_to_fahrenheit(degrees):
    return degrees * 9 / 5 + 32


def fahrenheit_to_celsius(degrees):
    return (degrees - 32) * 5 / 9


def c2f(degrees):
    warnings.warn("use celsius_to_fahrenheit", DeprecationWarning, stacklevel=2)
    return celsius_to_fahrenheit(degrees)


def f2c(degrees):
    warnings.warn("use fahrenheit_to_celsius", DeprecationWarning, stacklevel=2)
    return fahrenheit_to_celsius(degrees)
