"""Test CAME Domotic plausibility checks."""

from __future__ import annotations

import pytest

from custom_components.came_domotic.validation import (
    plausible_humidity,
    plausible_pressure,
    plausible_temperature,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (21.5, 21.5),
        (-10.0, -10.0),
        (0.0, 0.0),
        (-50.0, -50.0),
        (100.0, 100.0),
        (-50.1, None),
        (100.1, None),
        (6116.6, None),  # raw 0xEEEE decoded as a reading
        (None, None),
    ],
)
def test_plausible_temperature(value, expected):
    """Test temperatures outside -50..100 °C are discarded."""
    assert plausible_temperature(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (45.0, 45.0),
        (0.0, 0.0),
        (100.0, 100.0),
        (-0.1, None),
        (100.1, None),
        (None, None),
    ],
)
def test_plausible_humidity(value, expected):
    """Test humidity outside 0..100 % is discarded."""
    assert plausible_humidity(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1013.25, 1013.25),
        (300.0, 300.0),
        (1100.0, 1100.0),
        (299.9, None),
        (1100.1, None),
        (0.0, None),
        (None, None),
    ],
)
def test_plausible_pressure(value, expected):
    """Test pressure outside 300..1100 hPa is discarded."""
    assert plausible_pressure(value) == expected
