"""Plausibility checks for readings reported by the CAME Domotic server.

aiocamedomotic already returns ``None`` for analog readings the server marks
as unavailable (raw ``0xEEEE``, e.g. while a zone thermostat or probe is
unpowered or unreachable) or leaves out. These checks are a second safety net: any other
value outside a physically plausible range is also reported to Home Assistant
as ``None`` (state ``unknown``) so it never reaches history, long-term
statistics or automations.
"""

from __future__ import annotations

# Plausible range for temperatures, in °C. Wide enough for outdoor probes and
# hydronic system sensors, narrow enough to reject server placeholder values.
MIN_PLAUSIBLE_TEMPERATURE = -50.0
MAX_PLAUSIBLE_TEMPERATURE = 100.0

# Plausible range for relative humidity, in %.
MIN_PLAUSIBLE_HUMIDITY = 0.0
MAX_PLAUSIBLE_HUMIDITY = 100.0

# Plausible range for atmospheric pressure, in hPa. Covers sea-level extremes
# and stations up to about 9000 m.
MIN_PLAUSIBLE_PRESSURE = 300.0
MAX_PLAUSIBLE_PRESSURE = 1100.0


def _plausible(value: float | None, low: float, high: float) -> float | None:
    """Return ``value`` if it lies within ``[low, high]``, otherwise ``None``."""
    if value is None or not low <= value <= high:
        return None
    return value


def plausible_temperature(value: float | None) -> float | None:
    """Return the temperature in °C, or ``None`` if it is not plausible."""
    return _plausible(value, MIN_PLAUSIBLE_TEMPERATURE, MAX_PLAUSIBLE_TEMPERATURE)


def plausible_humidity(value: float | None) -> float | None:
    """Return the relative humidity in %, or ``None`` if it is not plausible."""
    return _plausible(value, MIN_PLAUSIBLE_HUMIDITY, MAX_PLAUSIBLE_HUMIDITY)


def plausible_pressure(value: float | None) -> float | None:
    """Return the atmospheric pressure in hPa, or ``None`` if it is not plausible."""
    return _plausible(value, MIN_PLAUSIBLE_PRESSURE, MAX_PLAUSIBLE_PRESSURE)
