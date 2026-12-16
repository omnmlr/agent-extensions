"""Synthetic price rules; integer cents to avoid currency rounding noise."""

RATES = {"Ground": 400, "Express": 1000}


def quote(service: str, kilos: int) -> int:
    if type(kilos) is not int or not 1 <= kilos <= 20:
        raise ValueError("Weight must be an integer from 1 to 20 kilograms.")
    return RATES[service] * kilos
