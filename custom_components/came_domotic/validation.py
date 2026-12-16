"""Plausibility checks for readings reported by the CAME Domotic server.

aiocamedomotic already returns ``None`` for readings the server marks as
unavailable (raw ``0xEEEE``, e.g. while a zone thermostat is unpowered or
unreachable) or leaves out. These checks are a second safety net: any other
value outside a physically plausible range is also reported to Home Assistant
as ``None`` (state ``unknown``) so it never reaches history, long-term
statistics or automations.
"""

from __future__ import annotations

import logging

_LOGGER = logging.getLogger(__name__)

# Plausible range for temperatures, in °C. Wide enough for outdoor probes and
# hydronic system sensors, narrow enough to reject server placeholder values.
MIN_PLAUSIBLE_TEMPERATURE = -50.0
MAX_PLAUSIBLE_TEMPERATURE = 100.0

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
    return _plausible(value, MIN_PLAUSIBLE_HUMIDITY, MAX_PLAUSIBLE_HUMIDITY, "humidity")
