"""Plausibility checks for readings reported by the CAME Domotic server.

The server sometimes reports placeholder values instead of a real reading, for
example 6116.6 °C (raw ``0xEEEE``) while a zone thermostat is unpowered or
unreachable. Values outside a physically plausible range are reported to Home
Assistant as ``None`` (state ``unknown``) so they never reach history,
long-term statistics or automations.
"""

from __future__ import annotations

import logging

_LOGGER = logging.getLogger(__name__)

# Plausible range for temperatures, in °C. Wide enough for outdoor probes and
# hydronic system sensors, narrow enough to reject server placeholder values.
MIN_PLAUSIBLE_TEMPERATURE = -50.0
MAX_PLAUSIBLE_TEMPERATURE = 110.0

# Plausible range for relative humidity, in %.
MIN_PLAUSIBLE_HUMIDITY = 0.0
MAX_PLAUSIBLE_HUMIDITY = 100.0


def _plausible(
    value: float | None, low: float, high: float, quantity: str
) -> float | None:
    """Return ``value`` if it lies within ``[low, high]``, otherwise ``None``."""
    if value is None:
        return None
    if low <= value <= high:
        return value
    _LOGGER.debug("Ignoring implausible %s reading: %s", quantity, value)
    return None


def plausible_temperature(value: float | None) -> float | None:
    """Return the temperature in °C, or ``None`` if it is not plausible."""
    return _plausible(
        value, MIN_PLAUSIBLE_TEMPERATURE, MAX_PLAUSIBLE_TEMPERATURE, "temperature"
    )


def plausible_humidity(value: float | None) -> float | None:
    """Return the relative humidity in %, or ``None`` if it is not plausible."""
    return _plausible(
        value, MIN_PLAUSIBLE_HUMIDITY, MAX_PLAUSIBLE_HUMIDITY, "humidity"
    )
